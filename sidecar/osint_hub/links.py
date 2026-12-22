"""Découverte de liens : trouver ce qui relie des entités venues de sources différentes.

1. Génération de candidats (règles, rapide) : même nom une fois les formes juridiques retirées, nom d'une
   organisation cité dans le titre ou l'extrait d'un marché ou d'un article, domaine cité, noms proches par
   le sens (embeddings).
2. Vérification (IA si disponible) : l'IA confirme ou écarte chaque paire, nomme la relation et justifie.

Les liens trouvés sont toujours « à vérifier » (pointillés) : l'utilisateur les valide sur la carte.
"""
from __future__ import annotations

import re
import unicodedata

from . import ai
from .search.embed import cosine

LEGAL = r"\b(s\.?a\.?s?|sarl|sasu|gmbh|ag|se|ltd|limited|inc|corp|plc|llc|oy|as|ab|bv|nv|spa|srl|kg|co)\b\.?"
SKIP = {"topic", "note"}


def norm_name(s: str) -> str:
    t = unicodedata.normalize("NFKD", s.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = re.sub(LEGAL, " ", t)
    return " ".join(re.sub(r"[^a-z0-9.]+", " ", t).split())


def _text(n: dict) -> str:
    return norm_name(f"{n.get('label', '')} {n.get('snippet', '')}")


def candidates(nodes: list[dict], edges: list[dict], embedder=None, limit: int = 40) -> list[tuple[dict, dict, str]]:
    linked = {frozenset((e["source"], e["target"])) for e in edges}
    pool = [n for n in nodes if n.get("type") not in SKIP]
    vecs = embedder.embed([n["label"] for n in pool]) if embedder and pool else None
    out: list[tuple[float, dict, dict, str]] = []
    for i, a in enumerate(pool):
        na = norm_name(a["label"])
        for j in range(i + 1, len(pool)):
            b = pool[j]
            if a.get("source") == b.get("source") and a["type"] == b["type"]:
                continue  # même source, même type : déjà structuré par la source
            if frozenset((a["id"], b["id"])) in linked:
                continue
            nb = norm_name(b["label"])
            reason, score = None, 0.0
            if na and na == nb and len(na) >= 3:
                reason, score = "même nom (formes juridiques ignorées)", 1.0
            elif a["type"] == "organization" and len(na) >= 4 and re.search(rf"\b{re.escape(na)}\b", _text(b)):
                reason, score = f"« {a['label']} » est cité dans {b['type']}", 0.9
            elif b["type"] == "organization" and len(nb) >= 4 and re.search(rf"\b{re.escape(nb)}\b", _text(a)):
                reason, score = f"« {b['label']} » est cité dans {a['type']}", 0.9
            elif a["type"] == "domain" and a["label"].lower() in (b.get("url", "") + b.get("snippet", "")).lower():
                reason, score = "domaine cité", 0.85
            elif b["type"] == "domain" and b["label"].lower() in (a.get("url", "") + a.get("snippet", "")).lower():
                reason, score = "domaine cité", 0.85
            elif vecs is not None:
                sim = cosine(vecs[i], vecs[j])
                if sim >= 0.86:
                    reason, score = f"noms très proches par le sens ({sim:.2f})", sim * 0.8
            if reason:
                out.append((score, a, b, reason))
    out.sort(key=lambda x: -x[0])
    return [(a, b, r) for _, a, b, r in out[:limit]]


VERIFY_SYSTEM = (
    "Tu es analyste OSINT. On te donne des paires d'entités issues de sources ouvertes différentes et l'indice "
    "qui les rapproche. Pour chaque paire, dis si un lien réel est établi par les informations fournies "
    "(valid), nomme la relation en quelques mots en français, du point de vue de la première entité "
    "(ex. « même entité que », « attributaire de », « acheteur de », « filiale de », « cité dans », « possède le domaine »), "
    "donne une confiance entre 0 et 1 et une justification courte fondée uniquement sur le texte fourni. "
    "Écarte les homonymes et les rapprochements trop vagues."
)
VERIFY_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["links"],
    "properties": {"links": {"type": "array", "items": {
        "type": "object", "additionalProperties": False,
        "required": ["i", "valid", "relation", "confidence", "reason"],
        "properties": {"i": {"type": "integer"}, "valid": {"type": "boolean"}, "relation": {"type": "string"},
                       "confidence": {"type": "number"}, "reason": {"type": "string"}}}}},
}


def _edge(a: dict, b: dict, label: str, note: str) -> dict:
    m = re.search(r"sur la page (\S+)", note)
    return {"id": f"link:{a['id']}->{b['id']}", "source": a["id"], "target": b["id"], "label": label,
            "origin": "suggested", "evidence_url": m.group(1) if m else (b.get("url") or a.get("url") or ""), "note": note}


async def web_candidates(nodes: list[dict], edges: list[dict], reader, max_pages: int = 15,
                         progress=None) -> tuple[list[tuple[dict, dict, str]], list[dict]]:
    """Lit les pages des entités (site du domaine, avis, article) et cherche les autres entités dedans.

    Renvoie (paires candidates, nouveaux domaines découverts en liens sortants)."""
    from .web import page_url
    linked = {frozenset((e["source"], e["target"])) for e in edges}
    pool = [n for n in nodes if n.get("type") not in SKIP]
    names = [(n, norm_name(n["label"])) for n in pool if n["type"] in ("organization", "domain")]
    known_domains = {n["label"].lower() for n in pool if n["type"] == "domain"}
    out, new_domains = [], {}
    targets = [n for n in pool if page_url(n)][:max_pages]
    for k, a in enumerate(targets):
        if progress:
            await progress(f"Lecture de la page {k + 1}/{len(targets)} : {page_url(a)}")
        try:
            page = await reader.fetch(page_url(a))
        except Exception:  # noqa: BLE001  une page défaillante n'interrompt pas l'analyse
            page = None
        if not page:
            continue
        text = norm_name(page["text"])
        for b, nb in names:
            if b["id"] == a["id"] or frozenset((a["id"], b["id"])) in linked or len(nb) < 4:
                continue
            hit = (b["type"] == "domain" and b["label"].lower() in page["domains"]) or re.search(rf"\b{re.escape(nb)}\b", text)
            if hit:
                i = text.find(nb)
                ctx = text[max(0, i - 80): i + len(nb) + 80] if i >= 0 else b["label"]
                out.append((a, b, f"« {b['label']} » apparaît sur la page {page['url']} : …{ctx}…"))
        if a["type"] in ("domain", "organization"):
            for d in page["domains"]:
                if d not in known_domains and not d.endswith((a["label"].lower(),)) and len(new_domains) < 15:
                    new_domains.setdefault(d, {"from": a, "url": page["url"]})
    return out, [{"domain": d, **v} for d, v in new_domains.items()]


async def discover(nodes: list[dict], edges: list[dict], provider=None, embedder=None,
                   min_confidence: float = 0.5, reader=None, progress=None) -> list[dict]:
    cands = candidates(nodes, edges, embedder)
    if reader:
        web, _ = await web_candidates(nodes, edges, reader, progress=progress)
        seen = {frozenset((a["id"], b["id"])) for a, b, _ in cands}
        cands = [c for c in web if frozenset((c[0]["id"], c[1]["id"])) not in seen] + cands
        cands = cands[:50]
    if not cands:
        return []
    if provider is None:
        label = lambda r: ("même entité probable que" if r.startswith("même nom")  # noqa: E731
                           else "mentionne" if "apparaît sur la page" in r else "lié à")
        return [_edge(a, b, label(r), f"Indice : {r} (non vérifié par IA)") for a, b, r in cands]
    lines = [f"{k}. A = [{a['type']}, {a.get('source')}] {a['label']} — {a.get('snippet', '')[:160]}\n"
             f"   B = [{b['type']}, {b.get('source')}] {b['label']} — {b.get('snippet', '')[:160]}\n   indice : {r[:400]}"
             for k, (a, b, r) in enumerate(cands)]
    out = await provider.complete_json(VERIFY_SYSTEM, "Paires :\n" + "\n".join(lines), VERIFY_SCHEMA)
    found = []
    for d in out.get("links", []):
        k = d.get("i")
        if not isinstance(k, int) or not 0 <= k < len(cands) or not d.get("valid"):
            continue
        conf = float(d.get("confidence") or 0)
        if conf < min_confidence:
            continue
        a, b, r = cands[k]
        found.append(_edge(a, b, (d.get("relation") or "lié à").strip()[:60],
                           f"{d.get('reason', '').strip()} (confiance {conf:.0%}, indice : {r}, vérifié par {provider.name})"))
    return found


async def discover_for_case(cases, store, embedder, case_id: str, deep: bool = True) -> dict:
    c = cases.get(case_id)
    from .web import WebReader
    provider = await ai.get_provider(store)
    reader = WebReader() if deep else None
    try:
        new = await discover(c["nodes"], c["edges"], provider, embedder, reader=reader)
    finally:
        if reader:
            await reader.client.aclose()
    have = {e["id"] for e in c["edges"]}
    new = [e for e in new if e["id"] not in have]
    cases.save(case_id, c["nodes"], c["edges"] + new)
    store.audit("links", c["name"], [provider.name] if provider else [], len(new), "ok")
    return {"edges": new, "ai": provider.name if provider else None}
