"""Chat avec l'IA, à côté de la carte.

L'IA voit la carte ouverte (entités, liens, synthèse) et peut, seule, lancer des actions en LECTURE :
recherche fédérée et consultation de la mémoire. Tout ce qui modifie la carte ou crée une surveillance
est renvoyé comme *suggestion* que l'utilisateur applique d'un clic (règle : pas d'écriture sans
confirmation). Fonctionne avec n'importe quel fournisseur (Claude, OpenRouter, Ollama) via une sortie
JSON structurée, sans dépendre d'un format d'appel d'outils propre à un fournisseur.
"""
from __future__ import annotations

from . import ai
from .policy import check_query

MAX_TOOL_STEPS = 2

SYSTEM = """Tu es l'assistant d'enquête OSINT de l'application OSINT Hub. Tu réponds en français.

Périmètre : organisations, domaines, infrastructures, marchés publics, événements, sujets. Pour une personne,
uniquement sa fonction publique (dirigeant, élu) avec source. Refuse poliment toute demande sur la vie privée
d'un particulier (adresse, famille, habitudes), les fuites de données ou le contournement de protections, explique
pourquoi et propose une alternative.

Règles de réponse :
- Appuie chaque fait sur une source : [C3] pour l'entité 3 de la carte, [R2] pour le résultat de recherche 2.
- Distingue fait sourcé, déduction (dis « je déduis ») et incertitude. Indique la date des informations.
- Si tu ne sais pas ou si rien n'a été trouvé, dis-le. N'invente jamais.

Outils en lecture que tu peux lancer toi-même (champ "tool") :
- "search" : recherche fédérée dans les sources ouvertes (champ "query", court et précis).
- "memory" : questions déjà posées par l'utilisateur sur ce sujet (champ "query").
- "none" : tu as assez d'éléments, réponds.
Si tu lances un outil, "reply" peut rester vide ; tu recevras les résultats puis répondras.

Suggestions (champ "suggestions", 0 à 3) : actions que l'utilisateur pourra appliquer d'un clic :
- "explore" : lancer une exploration automatique en carte sur "query".
- "add_to_map" : ajouter le résultat de recherche numéro "ref" (ex. "R2") à la carte.
- "find_links" : chercher les liens entre les sources de la carte ouverte.
- "watch" : surveiller "query" chaque semaine.
"""

SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["reply", "tool", "query", "suggestions"],
    "properties": {
        "reply": {"type": "string"},
        "tool": {"type": "string", "enum": ["none", "search", "memory"]},
        "query": {"type": "string"},
        "suggestions": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["type", "label", "query", "ref"],
            "properties": {"type": {"type": "string", "enum": ["explore", "add_to_map", "find_links", "watch"]},
                           "label": {"type": "string"}, "query": {"type": "string"}, "ref": {"type": "string"}}}},
    },
}


def case_context(case: dict | None, max_nodes: int = 80) -> str:
    if not case:
        return "Aucune carte ouverte."
    nodes = [n for n in case["nodes"]][:max_nodes]
    idx = {n["id"]: k + 1 for k, n in enumerate(nodes)}
    lines = [f"Carte ouverte : « {case['name']} » ({len(case['nodes'])} entités, {len(case['edges'])} liens)."]
    lines += [f"[C{idx[n['id']]}] {n['type']} · {n['label']} · {n.get('source')} · {str(n.get('date') or '')[:10]}"
              f" — {n.get('snippet', '')[:120]}" + (f" · note : {n['note']}" if n.get("note") else "") for n in nodes]
    rel = [f"[C{idx[e['source']]}] → {e.get('label')} → [C{idx[e['target']]}]"
           + (" (à vérifier)" if e.get("origin") == "suggested" else "")
           for e in case["edges"] if e["source"] in idx and e["target"] in idx][:120]
    if rel:
        lines += ["Liens :"] + rel
    if case.get("summary"):
        lines += ["Synthèse existante :", case["summary"][:2500]]
    return "\n".join(lines)


async def chat(api, messages: list[dict], case_id: str | None = None) -> dict:
    last = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")
    v = check_query(last)
    if not v.allowed:
        api.store.audit("chat", last, [], 0, "refused")
        return {"reply": f"Je ne peux pas faire cette recherche : {v.reason}\n\n{v.alternative}",
                "steps": [], "suggestions": [], "provider": None, "results": []}

    provider = await ai.get_provider(api.store)
    if not provider:
        return {"reply": "Aucune IA n'est configurée. Ajoutez une clé (Claude ou OpenRouter) ou lancez Ollama, "
                         "dans la page « IA et clés ».", "steps": [], "suggestions": [], "provider": None, "results": []}

    case = None
    if case_id:
        try:
            case = api.cases.get(case_id)
        except KeyError:
            case = None
    history = "\n".join(f"{'Utilisateur' if m['role'] == 'user' else 'Assistant'} : {m['content']}"
                        for m in messages[-12:])
    context = case_context(case)
    results: list[dict] = []
    steps: list[dict] = []
    tool_notes = ""
    out: dict = {}

    for step in range(MAX_TOOL_STEPS + 1):
        prompt = f"{context}\n\nConversation :\n{history}{tool_notes}"
        if step == MAX_TOOL_STEPS:
            prompt += "\n\nTu as utilisé tous tes outils : réponds maintenant avec \"tool\": \"none\"."
        out = await provider.complete_json(SYSTEM, prompt, SCHEMA)
        tool, query = out.get("tool", "none"), (out.get("query") or "").strip()
        if tool == "none" or not query or step == MAX_TOOL_STEPS:
            break
        if not check_query(query).allowed:
            tool_notes += f"\n\n[Outil {tool} « {query} » refusé : hors périmètre.]"
            steps.append({"tool": tool, "query": query, "count": 0, "refused": True})
            continue
        if tool == "search":
            r = await api.engine.search(query, limit=8)
            start = len(results)
            results += [i.to_dict() for i in r.items]
            lines = [f"[R{start + k + 1}] {i.entity_type} · {i.title} · {i.source} ({i.reliability}) · "
                     f"{str(i.date or '')[:10]} — {i.snippet[:140]}" for k, i in enumerate(r.items)]
            errs = f" Sources en erreur : {', '.join(r.errors)}." if r.errors else ""
            tool_notes += f"\n\n[Résultats de la recherche « {query} » :{errs}]\n" + ("\n".join(lines) or "aucun résultat")
            steps.append({"tool": "search", "query": query, "count": len(r.items)})
        elif tool == "memory":
            hits = api.engine.memory.similar(query)
            lines = [f"- « {m['question']} » ({m['kind']}, {m['ts'][:10]}, {m['n_results']} résultats)" for m in hits]
            tool_notes += f"\n\n[Mémoire pour « {query} » :]\n" + ("\n".join(lines) or "rien de proche")
            steps.append({"tool": "memory", "query": query, "count": len(hits)})

    sugg = []
    for s in out.get("suggestions", [])[:3]:
        if s.get("type") == "add_to_map":
            ref = (s.get("ref") or "").upper().lstrip("R")
            if not ref.isdigit() or not 1 <= int(ref) <= len(results):
                continue
            s = s | {"item": results[int(ref) - 1]}
        if s.get("type") in ("explore", "watch") and not check_query(s.get("query", "")).allowed:
            continue
        sugg.append(s)
    api.store.audit("chat", last, [f"{st['tool']}:{st['query']}" for st in steps], len(results), "ok")
    return {"reply": out.get("reply", "").strip() or "(pas de réponse)", "steps": steps, "suggestions": sugg,
            "provider": provider.name, "results": results}
