"""Couche IA : interface commune, fournisseurs Ollama (local, hors ligne) et Claude (clé de l'utilisateur).

L'IA ne fait que deux choses dans l'exploration : trier les pistes (pertinence pour la question) et
rédiger une synthèse où chaque affirmation renvoie à une entité de la carte. Elle ne voit que les
métadonnées collectées ; elle ne déclenche aucune action d'écriture ou d'envoi.
"""
from __future__ import annotations

import json
import os
from abc import ABC, abstractmethod

import httpx

from .secrets import get_secret

OLLAMA_URL = os.environ.get("OLLAMA_HOST", "http://localhost:11434")


class Provider(ABC):
    name: str

    @abstractmethod
    async def complete(self, system: str, prompt: str, schema: dict | None = None) -> str:
        """Renvoie du texte ; avec `schema`, du JSON conforme au schéma."""

    async def complete_json(self, system: str, prompt: str, schema: dict) -> dict:
        raw = await self.complete(system, prompt, schema)
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            start, end = raw.find("{"), raw.rfind("}")
            return json.loads(raw[start:end + 1]) if start >= 0 else {}


class OllamaProvider(Provider):
    def __init__(self, model: str = "qwen2.5:7b"):
        self.model = model
        self.name = f"ollama:{model}"

    async def complete(self, system: str, prompt: str, schema: dict | None = None) -> str:
        async with httpx.AsyncClient(timeout=180) as c:
            r = await c.post(f"{OLLAMA_URL}/api/chat", json={
                "model": self.model, "stream": False, "format": schema or None,
                "options": {"temperature": 0.2},
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]})
            r.raise_for_status()
            return r.json()["message"]["content"]

    @staticmethod
    async def models() -> list[str]:
        try:
            async with httpx.AsyncClient(timeout=3) as c:
                r = await c.get(f"{OLLAMA_URL}/api/tags")
                return [m["name"] for m in r.json().get("models", [])]
        except Exception:  # noqa: BLE001
            return []


class ClaudeProvider(Provider):
    MODEL = "claude-opus-5-5"

    def __init__(self, api_key: str):
        import anthropic
        self.client = anthropic.AsyncAnthropic(api_key=api_key)
        self.name = f"claude:{self.MODEL}"

    async def complete(self, system: str, prompt: str, schema: dict | None = None) -> str:
        kwargs: dict = {"output_config": {"effort": "low" if schema else "medium"}}
        if schema:
            kwargs["output_config"]["format"] = {"type": "json_schema", "schema": schema}
        resp = await self.client.beta.messages.create(
            model=self.MODEL, max_tokens=16000, system=system,
            messages=[{"role": "user", "content": prompt}],
            betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kwargs)
        if resp.stop_reason == "refusal":
            raise RuntimeError("Claude a refusé la demande.")
        return "".join(b.text for b in resp.content if b.type == "text")


class OpenRouterProvider(Provider):
    """OpenRouter : une clé, des centaines de modèles (Claude, GPT, Mistral, Llama…). Clé de l'utilisateur."""
    URL = "https://openrouter.ai/api/v1"
    DEFAULT_MODEL = "anthropic/claude-sonnet-4.5"

    def __init__(self, api_key: str, model: str | None = None):
        self.key = api_key
        self.model = model or self.DEFAULT_MODEL
        self.name = f"openrouter:{self.model}"

    async def complete(self, system: str, prompt: str, schema: dict | None = None) -> str:
        body: dict = {"model": self.model, "temperature": 0.2,
                      "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]}
        if schema:
            body["response_format"] = {"type": "json_schema",
                                       "json_schema": {"name": "result", "strict": True, "schema": schema}}
        async with httpx.AsyncClient(timeout=180) as c:
            r = await c.post(f"{self.URL}/chat/completions", json=body, headers={
                "Authorization": f"Bearer {self.key}", "X-Title": "OSINT Hub"})
            if r.status_code >= 400:
                raise RuntimeError(f"OpenRouter {r.status_code} : {r.text[:200]}")
            return r.json()["choices"][0]["message"]["content"] or ""

    @staticmethod
    async def key_info(api_key: str) -> dict:
        """Crédit et limites de la clé (endpoint public d'OpenRouter)."""
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.get(f"{OpenRouterProvider.URL}/key", headers={"Authorization": f"Bearer {api_key}"})
            r.raise_for_status()
            return r.json().get("data", {})


PROVIDERS = ("auto", "claude", "openrouter", "ollama", "none")


def settings(store) -> dict:
    g = (lambda k, d: store.get_setting(k, d)) if store else (lambda k, d: d)
    return {"provider": g("ai_provider", "auto"), "openrouter_model": g("openrouter_model", OpenRouterProvider.DEFAULT_MODEL),
            "ollama_model": g("ollama_model", "")}


def keys_present() -> dict:
    return {"claude": bool(get_secret("anthropic") or os.environ.get("ANTHROPIC_API_KEY")),
            "openrouter": bool(get_secret("openrouter") or os.environ.get("OPENROUTER_API_KEY"))}


async def get_provider(store=None, preference: str | None = None) -> Provider | None:
    """`auto` : Claude si une clé est enregistrée, puis OpenRouter, puis Ollama s'il tourne, sinon aucune IA."""
    cfg = settings(store)
    pref = preference or cfg["provider"]
    if pref == "none":
        return None
    claude_key = get_secret("anthropic") or os.environ.get("ANTHROPIC_API_KEY")
    if pref in ("auto", "claude") and claude_key:
        return ClaudeProvider(claude_key)
    or_key = get_secret("openrouter") or os.environ.get("OPENROUTER_API_KEY")
    if pref in ("auto", "openrouter") and or_key:
        return OpenRouterProvider(or_key, cfg["openrouter_model"])
    if pref in ("auto", "ollama"):
        models = await OllamaProvider.models()
        if models:
            chosen = cfg["ollama_model"] if cfg["ollama_model"] in models else next(
                (m for m in models if m.startswith("qwen2.5:") and "vl" not in m), models[0])
            return OllamaProvider(chosen)
    return None


# --- tâches ---

TRIAGE_SYSTEM = (
    "Tu es analyste OSINT. On te donne une question d'enquête et des entités candidates trouvées dans des "
    "sources ouvertes. Pour chacune, dis si elle est pertinente pour la question (keep) et si elle mérite "
    "d'être explorée davantage (expand). Sois strict : écarte les homonymes, fonds, produits financiers et "
    "résultats sans lien clair. N'explore jamais une entité qui désigne un particulier."
)
TRIAGE_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["decisions"],
    "properties": {"decisions": {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "required": ["i", "keep", "expand"],
        "properties": {"i": {"type": "integer"}, "keep": {"type": "boolean"}, "expand": {"type": "boolean"}}}}},
}


async def triage(provider: Provider, question: str, nodes: list[dict]) -> dict[str, tuple[bool, bool]]:
    lines = [f"{k}. [{n['type']}] {n['label']} — {n.get('snippet', '')[:160]} ({n.get('source')})"
             for k, n in enumerate(nodes)]
    out = await provider.complete_json(TRIAGE_SYSTEM, f"Question : {question}\n\nCandidats :\n" + "\n".join(lines),
                                       TRIAGE_SCHEMA)
    res = {}
    for d in out.get("decisions", []):
        if isinstance(d.get("i"), int) and 0 <= d["i"] < len(nodes):
            res[nodes[d["i"]]["id"]] = (bool(d.get("keep")), bool(d.get("expand")))
    return res


SYNTH_SYSTEM = (
    "Tu es analyste OSINT. Rédige en français une synthèse factuelle à partir UNIQUEMENT des entités et liens "
    "fournis. Règles : chaque affirmation cite sa source par son numéro entre crochets, ex. [3]. Distingue "
    "clairement : **Faits sourcés**, **Déductions** (signalées comme telles) et **Incertitudes / à vérifier**. "
    "Les liens marqués « à vérifier » sont des correspondances non confirmées. Indique la date des informations "
    "quand elle est connue. Si les données ne permettent pas de répondre, dis-le. N'invente rien. "
    "Pas d'information sur la vie privée de personnes. Format Markdown, 250 à 500 mots."
)


async def synthesize(provider: Provider, question: str, nodes: list[dict], edges: list[dict],
                     previous: dict | None = None) -> str:
    idx = {n["id"]: k + 1 for k, n in enumerate(nodes)}
    ent = [f"[{idx[n['id']]}] ({n['type']}, source {n.get('source')}, date {str(n.get('date') or '?')[:10]}) "
           f"{n['label']} — {n.get('snippet', '')[:200]}" for n in nodes]
    rel = [f"[{idx[e['source']]}] → {e.get('label')} → [{idx[e['target']]}]"
           + (" (à vérifier)" if e.get("origin") == "suggested" else "")
           for e in edges if e["source"] in idx and e["target"] in idx]
    prompt = f"Question : {question}\n\nEntités :\n" + "\n".join(ent) + "\n\nLiens :\n" + "\n".join(rel)
    if previous:
        prompt += (f"\n\nContexte : la même question a déjà été explorée le {previous['date']}.\n"
                   f"Entités nouvelles depuis : {', '.join(previous['new']) or 'aucune'}\n"
                   f"Entités absentes cette fois : {', '.join(previous['gone']) or 'aucune'}\n"
                   f"Synthèse précédente (pour comparaison, non sourcée ici) :\n{(previous.get('summary') or 'aucune')[:3000]}\n\n"
                   "Ajoute une section **Ce qui a changé depuis le " + previous["date"] + "** en tête. "
                   "Une entité absente n'a pas forcément disparu : la source a pu ne pas la renvoyer.")
    text = await provider.complete(SYNTH_SYSTEM, prompt)
    refs = "\n".join(f"[{idx[n['id']]}] {n['label']} — {n.get('url') or n.get('source')}" for n in nodes)
    return f"{text.strip()}\n\n---\n**Références**\n\n{refs}\n\n*Synthèse générée par {provider.name}. À vérifier avant toute utilisation.*"
