"""Découverte de liens : trouver ce qui relie des entités venues de sources différentes.

1. Indices (règles, rapide) : identifiants partagés (SIREN, LEI, CVE…), noms cités, domaines, parties d'un marché,
   dirigeants déclarés, termes rares, dates, voisins communs. Les indices faibles se cumulent.
2. Vérification (IA si disponible) : l'IA confirme ou écarte chaque paire, qualifie la force du lien et donne
   l'explication banale possible.
3. Liens discrets (IA) : elle relit toute la carte et propose ce que les règles ont manqué. Chaque proposition doit
   citer un extrait exact des deux entités ; le code le contrôle et rejette le reste.

Les liens trouvés sont toujours « à vérifier » (pointillés) : l'utilisateur les valide sur la carte.
"""
from __future__ import annotations

import asyncio
import re
import unicodedata

from . import ai
from .search.embed import cosine

LEGAL = r"\b(s\.?a\.?s?|sarl|sasu|gmbh|ag|se|ltd|limited|inc|corp|plc|llc|oy|as|ab|bv|nv|spa|srl|kg|co)\b\.?"
SKIP = {"topic", "note", "account"}


def norm_name(s: str) -> str:
    t = unicodedata.normalize("NFKD", s.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = re.sub(LEGAL, " ", t)
    return " ".join(re.sub(r"[^a-z0-9.]+", " ", t).split())


def _text(n: dict) -> str:
    return norm_name(f"{n.get('label', '')} {n.get('snippet', '')}")


PLATFORMS = {"wikidata.org", "gleif.org", "ror.org", "doi.org", "google.com", "facebook.com", "linkedin.com", "x.com", "twitter.com",
             "youtube.com", "instagram.com", "wikipedia.org", "github.com"}
SLD = {"co", "com", "gouv", "gov", "ac", "org", "net", "asso"}
STOP = {"avis", "projet", "contrat", "siege", "dirigeants", "france", "paris", "europe", "european", "services", "service", "marche",
        "marches", "publics", "public", "travaux", "fourniture", "fournitures", "societe", "company", "group", "groupe", "statut", "active",
        "acheteur", "attributaire", "site", "https", "http", "international", "national", "general", "department", "commerce", "tribunal",
        "greffe", "certificat", "contribution", "maintenance", "transport", "association", "personne", "morale", "commerciale", "ouverts"}
IDS = [(re.compile(r"\bLEI ([A-Z0-9]{18}\d{2})\b"), "LEI"), (re.compile(r"\bROR (0[a-z0-9]{8})\b"), "ROR"),
       (re.compile(r"\bRNA (W\d{9})\b"), "RNA"), (re.compile(r"\b(CVE-\d{4}-\d{4,7})\b", re.I), "CVE"),
       (re.compile(r"\b(NCT\d{8})\b"), "essai"), (re.compile(r"\b(10\.\d{4,9}/[^\s·]+)"), "DOI"),
       (re.compile(r"\bProjet UE (\d{6,9})\b"), "projet UE")]
ROLES = re.compile(r"\b(attributaire|acheteur|promoteur|emprunteur|exécution) : ([^·]+)")
OFFICERS = re.compile(r"dirigeants : ([^·]+)")
DOMAIN = re.compile(r"\b((?:[a-z0-9-]+\.)+[a-z]{2,24})\b", re.I)


def base_domain(d: str) -> str:
    p = d.lower().removeprefix("www.").split(".")
    return ".".join(p[-3:] if len(p) > 2 and p[-2] in SLD and len(p[-1]) <= 3 else p[-2:])


def signals(n: dict) -> dict[tuple[str, str], float]:
    """Indices portés par une entité : (nature, valeur) → force si une autre entité porte le même."""
    label, snippet = n.get("label") or "", n.get("snippet") or ""
    text = f"{label} · {snippet}"
    out: dict[tuple[str, str], float] = {}
    for rx, kind in IDS:
        for v in rx.findall(text):
            out[(kind, v.upper())] = 0.95
    for group in re.findall(r"\bSIREN (\d{9}(?:, \d{9})*)", text):
        for v in group.split(", "):
            out[("SIREN", v)] = 0.95
    own = {"sirene": "SIREN", "gleif": "LEI", "ror": "ROR"}.get(n.get("source") or "")
    if own and n.get("source_id"):
        out[(own, str(n["source_id"]).upper())] = 0.95
    for d in DOMAIN.findall(label if n.get("type") == "domain" else snippet):
        b = base_domain(d)
        if b not in PLATFORMS and not b.replace(".", "").isdigit() and len(b) > 4:
            out[("domaine", b)] = 0.7
    for role, who in ROLES.findall(snippet):
        w = norm_name(who)
        if len(w) >= 4:
            out[("partie citée", w)] = 0.55
    for group in OFFICERS.findall(snippet):
        for person in re.findall(r"([^,(]+) \([^)]*\)", group):
            w = norm_name(person)
            if " " in w:  # prénom et nom ; reste un indice, à cause des homonymes
                out[("dirigeant déclaré (homonymie possible)", w)] = 0.5
    for w in set(re.findall(r"[a-z0-9]{6,}", norm_name(re.sub(r"https?://\S+", " ", text)))):
        if w not in STOP and not any(c.isdigit() for c in w):  # les identifiants sont déjà traités plus haut
            out[("terme rare", w)] = 0.14
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(n.get("date") or "")[:10]):
        out[("même date", str(n["date"])[:10])] = 0.12
    return out


def conflicting_ids(a: dict, b: dict) -> str | None:
    """Deux organisations qui ont chacune leur LEI (ou SIREN…) et pas le même sont deux entités distinctes."""
    for kind in ("LEI", "SIREN", "ROR", "RNA"):
        va, vb = ({v for k, v in s if k == kind} for s in (a, b))
        if va and vb and not va & vb:
            return kind
    return None


def candidates(nodes: list[dict], edges: list[dict], embedder=None, limit: int = 60) -> list[tuple[dict, dict, str]]:
    """Paires à examiner, de l'identifiant partagé à la convergence d'indices minuscules.

    Un indice partagé par beaucoup d'entités n'apprend rien : sa force baisse avec sa fréquence. Les indices d'une
    même paire se cumulent (1 - produit des échecs), donc plusieurs indices faibles peuvent faire une piste."""
    linked = {frozenset((e["source"], e["target"])) for e in edges}
    pool = [n for n in nodes if n.get("type") not in SKIP]
    vecs = embedder.embed([n["label"] for n in pool]) if embedder and pool else None
    names, texts, sigs = [norm_name(n["label"]) for n in pool], [_text(n) for n in pool], [signals(n) for n in pool]
    freq: dict[tuple[str, str], int] = {}
    for sg in sigs:
        for key in sg:
            freq[key] = freq.get(key, 0) + 1
    skip_ids = {n["id"] for n in nodes if n.get("type") in SKIP}
    neigh: dict[str, set[str]] = {}
    for e in edges:
        if not {e["source"], e["target"]} & skip_ids:
            neigh.setdefault(e["source"], set()).add(e["target"])
            neigh.setdefault(e["target"], set()).add(e["source"])
    label_of = {n["id"]: n["label"] for n in nodes}

    out: list[tuple[float, dict, dict, str]] = []
    for i, a in enumerate(pool):
        na = names[i]
        for j in range(i + 1, len(pool)):
            b, nb = pool[j], names[j]
            if frozenset((a["id"], b["id"])) in linked:
                continue
            same_kind = a.get("source") == b.get("source") and a["type"] == b["type"]
            found: list[tuple[float, str]] = []
            if not same_kind:  # même source, même type : déjà structuré par la source
                if na and na == nb and len(na) >= 3:
                    diff = conflicting_ids(sigs[i], sigs[j]) if a["type"] == b["type"] == "organization" else None
                    found.append((0.3, f"noms semblables mais {diff} différents : entités distinctes, peut-être du même groupe") if diff
                                 else (0.9, "même nom (formes juridiques ignorées)"))
                elif a["type"] == "organization" and len(na) >= 4 and re.search(rf"\b{re.escape(na)}\b", texts[j]):
                    found.append((0.8, f"« {a['label']} » est cité dans {b['type']}"))
                elif b["type"] == "organization" and len(nb) >= 4 and re.search(rf"\b{re.escape(nb)}\b", texts[i]):
                    found.append((0.8, f"« {b['label']} » est cité dans {a['type']}"))
                elif vecs is not None and (sim := cosine(vecs[i], vecs[j])) >= 0.86:
                    found.append((sim * 0.6, f"noms très proches par le sens ({sim:.2f})"))
            for key in sigs[i].keys() & sigs[j].keys():
                kind, value = key
                if same_kind and not kind.startswith("dirigeant"):
                    continue
                if kind == "terme rare" and freq[key] > max(3, len(pool) // 12):
                    continue
                w = sigs[i][key] * (1 if freq[key] <= 4 or sigs[i][key] > 0.9 else 4 / freq[key])
                found.append((w, f"{kind} : {value}"))
            common = (neigh.get(a["id"], set()) & neigh.get(b["id"], set())) if not same_kind else set()
            if len(common) >= 2:
                found.append((0.3, "voisins communs : " + ", ".join(sorted(label_of.get(c, c) for c in common)[:3])))
            miss = 1.0
            for w, _ in found:
                miss *= 1 - min(w, 0.99)
            if 1 - miss >= 0.25:
                found.sort(key=lambda x: -x[0])
                out.append((1 - miss, a, b, " + ".join(r for _, r in found[:6])))
    out.sort(key=lambda x: -x[0])
    # une entité très citée ne doit pas occuper toute la liste : au plus 8 pistes chacune, puis on complète
    first, rest, count = [], [], {}
    for _, a, b, r in out:
        full = max(count.get(a["id"], 0), count.get(b["id"], 0)) >= 8
        (rest if full else first).append((a, b, r))
        if not full:
            for n in (a, b):
                count[n["id"]] = count.get(n["id"], 0) + 1
    return (first + rest)[:limit]


VERIFY_SYSTEM = ai.EXPERT + """
Tâche : vérifier des rapprochements. On te donne des paires d'entités et les indices qui les rapprochent. Pour chaque paire :
- "valid" : un lien réel est établi ou plausible d'après les informations fournies. Garde un lien faible s'il repose sur un indice \
précis, avec une confiance basse ; écarte un simple vocabulaire commun, un homonyme manifeste ou un rapprochement vague.
- "relation" : quelques mots en français, du point de vue de A (« même entité que », « attributaire de », « acheteur de », \
« filiale de », « cité dans », « possède le domaine », « dirigeant commun avec »).
- "confidence" : 0,9 et plus pour un identifiant exact ; 0,6 à 0,85 pour des indices convergents ; 0,3 à 0,55 pour un indice faible.
- "evidence" : court extrait recopié mot pour mot de A, de B ou de l'indice, qui fonde le lien.
- "reason" : justification en une phrase. "alternative" : l'explication banale possible, ou une chaîne vide."""
VERIFY_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["links"],
    "properties": {"links": {"type": "array", "items": {
        "type": "object", "additionalProperties": False,
        "required": ["i", "valid", "relation", "confidence", "evidence", "reason", "alternative"],
        "properties": {"i": {"type": "integer"}, "valid": {"type": "boolean"}, "relation": {"type": "string"},
                       "confidence": {"type": "number"}, "evidence": {"type": "string"}, "reason": {"type": "string"},
                       "alternative": {"type": "string"}}}}},
}

HIDDEN_SYSTEM = ai.EXPERT + """
Tâche : trouver les liens que les règles automatiques ont manqués. On te donne toute la carte. Cherche les rapprochements \
discrets entre deux entités non reliées : sigle et nom complet, ancien et nouveau nom, graphies différentes, projet et marché \
portant sur le même objet, société et sous-domaine qui porte sa marque, chronologie révélatrice, intermédiaire commun.
Pour chaque lien : numéros "a" et "b", "relation" du point de vue de a, "confidence" (0,3 faible à 0,9 établi), "reason" en une phrase, \
"alternative" (explication banale possible), et surtout "evidence_a" et "evidence_b" : un extrait recopié mot pour mot du texte de \
chaque entité. Un lien sans extrait exact des deux côtés sera rejeté. Au plus 12 liens, aucun si rien n'est fondé."""
HIDDEN_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["links"],
    "properties": {"links": {"type": "array", "items": {
        "type": "object", "additionalProperties": False,
        "required": ["a", "b", "relation", "confidence", "evidence_a", "evidence_b", "reason", "alternative"],
        "properties": {"a": {"type": "integer"}, "b": {"type": "integer"}, "relation": {"type": "string"},
                       "confidence": {"type": "number"}, "evidence_a": {"type": "string"}, "evidence_b": {"type": "string"},
                       "reason": {"type": "string"}, "alternative": {"type": "string"}}}}},
}


def _quoted(quote: str, source: str) -> bool:
    """L'extrait cité par l'IA figure-t-il vraiment dans le texte ? (casse, accents et ponctuation ignorés)"""
    q = norm_name(quote or "")
    return len(q) >= 3 and q in norm_name(source)


def strength(conf: float) -> str:
    return "établi" if conf >= 0.85 else "probable" if conf >= 0.6 else "faible"


def _conf(d: dict) -> float:
    try:
        return min(max(float(d.get("confidence") or 0), 0.0), 1.0)
    except (TypeError, ValueError):
        return 0.0


def _note(d: dict, conf: float, origin: str) -> str:
    alt = (d.get("alternative") or "").strip()
    return (f"Lien {strength(conf)} ({conf:.0%}). {(d.get('reason') or '').strip()}" + (f" Autre explication possible : {alt}" if alt else "")
            + f" ({origin})")


async def hidden_links(provider, nodes: list[dict], edges: list[dict], min_confidence: float) -> list[dict]:
    pool = [n for n in nodes if n.get("type") not in SKIP][:120]
    if len(pool) < 3:
        return []
    linked = {frozenset((e["source"], e["target"])) for e in edges}
    out = await provider.complete_json(HIDDEN_SYSTEM, ai.describe(pool, edges), HIDDEN_SCHEMA, effort="high")
    found = []
    for d in out.get("links") or []:
        i, j = d.get("a"), d.get("b")
        if not (isinstance(i, int) and isinstance(j, int) and i != j and 1 <= i <= len(pool) and 1 <= j <= len(pool)):
            continue
        a, b, conf = pool[i - 1], pool[j - 1], _conf(d)
        pair = frozenset((a["id"], b["id"]))
        if conf < min_confidence or pair in linked:
            continue
        if not (_quoted(d.get("evidence_a"), f"{a['label']} {a.get('snippet', '')}") and _quoted(d.get("evidence_b"), f"{b['label']} {b.get('snippet', '')}")):
            continue  # preuve introuvable dans les données : lien inventé
        linked.add(pair)
        found.append(_edge(a, b, (d.get("relation") or "lié à").strip()[:60], _note(
            d, min(conf, 0.84), f"extraits : « {d['evidence_a'][:120]} » / « {d['evidence_b'][:120]} », proposé par {provider.name}")))
    return found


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
                   min_confidence: float = 0.3, reader=None, progress=None) -> list[dict]:
    cands = candidates(nodes, edges, embedder)
    if reader:
        web, _ = await web_candidates(nodes, edges, reader, progress=progress)
        pairs = {frozenset((a["id"], b["id"])): (a, b, r) for a, b, r in cands}
        merged = []
        for a, b, r in web:  # une page lue s'ajoute aux autres indices de la paire
            old = pairs.pop(frozenset((a["id"], b["id"])), None)
            merged.append((a, b, r + (f" + {old[2]}" if old else "")))
        cands = (merged + list(pairs.values()))[:75]
    if provider is None:
        def label(r: str) -> str:
            return ("même entité probable que" if r.startswith(("même nom", "SIREN", "LEI", "ROR")) else "mentionne" if "apparaît sur la page" in r
                    else "indices communs avec" if r.startswith(("terme rare", "même date", "voisins", "dirigeant", "noms semblables")) else "lié à")
        return [_edge(a, b, label(r), f"Indice : {r} (non vérifié par IA)") for a, b, r in cands]

    async def verify(batch: list[tuple[dict, dict, str]]) -> list[dict]:
        lines = [f"{k}. A = [{a['type']}, {a.get('source')}, {str(a.get('date') or '?')[:10]}] {a['label']} — {(a.get('snippet') or '')[:260]}\n"
                 f"   B = [{b['type']}, {b.get('source')}, {str(b.get('date') or '?')[:10]}] {b['label']} — {(b.get('snippet') or '')[:260]}\n"
                 f"   indices : {r[:500]}" for k, (a, b, r) in enumerate(batch)]
        out = await provider.complete_json(VERIFY_SYSTEM, "Paires :\n" + "\n".join(lines), VERIFY_SCHEMA, effort="high")
        found = []
        for d in out.get("links") or []:
            k = d.get("i")
            if not isinstance(k, int) or not 0 <= k < len(batch) or not d.get("valid"):
                continue
            a, b, r = batch[k]
            conf = _conf(d)
            if "evidence" in d and not _quoted(d["evidence"], f"{a['label']} {a.get('snippet', '')} {b['label']} {b.get('snippet', '')} {r}"):
                conf *= 0.5  # extrait introuvable : la confiance annoncée ne vaut plus grand-chose
            if conf >= min_confidence:
                found.append(_edge(a, b, (d.get("relation") or "lié à").strip()[:60], _note(d, conf, f"indices : {r}, vérifié par {provider.name}")))
        return found

    async def safe(job, what: str) -> list[dict]:
        try:
            return await job
        except Exception as e:  # noqa: BLE001  un lot en échec ne fait pas perdre les autres
            errors.append(e)
            if progress:
                await progress(f"{what} impossible : {e}")
            return []

    errors: list[Exception] = []
    batches = [cands[k:k + 25] for k in range(0, len(cands), 25)]
    done = await asyncio.gather(*(safe(verify(b), "Vérification d'un lot de liens") for b in batches))
    found = [e for part in done for e in part]
    if progress:
        await progress(f"{len(found)} liens retenus sur {len(cands)} pistes. Recherche des liens discrets…")
    found += await safe(hidden_links(provider, nodes, edges + found, min_confidence), "Recherche des liens discrets")
    if errors and not found and len(errors) == len(batches) + 1:
        raise errors[0]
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
    c = cases.get(case_id)  # relu : la carte a pu être modifiée pendant la recherche
    have = {e["id"] for e in c["edges"]}
    new = [e for e in new if e["id"] not in have]
    cases.save(case_id, c["nodes"], c["edges"] + new)
    store.audit("links", c["name"], [provider.name] if provider else [], len(new), "ok")
    return {"edges": new, "ai": provider.name if provider else None}
