"""Exploration automatique : une recherche → une carte, en suivant les pivots de proche en proche.

Niveau 0 : recherche fédérée sur la question ; les meilleurs résultats deviennent les nœuds de départ.
Niveaux suivants : chaque nœud retenu « à explorer » lance ses pivots (maison mère, filiales, marchés,
sous-domaines, sanctions…) ; les nouveaux nœuds sont triés (par l'IA si disponible, sinon par règles) et
les plus pertinents sont explorés à leur tour, dans la limite de la profondeur et du nombre de nœuds.

Avec une IA, l'enquête continue ensuite en boucle : elle pose des hypothèses et choisit elle-même les recherches
suivantes, jusqu'à ce qu'elles n'apportent plus rien ou que le budget soit atteint.

Garde-fous : la question et chaque nœud passent par le garde-fou de périmètre ; aucune
personne n'est explorée, sauf un responsable public (ses fonctions, comptes et déclarations officielles) ; tout est journalisé ;
budget borné (profondeur, nœuds, résultats par pivot).
"""
from __future__ import annotations

import asyncio
import hashlib
import math
from typing import Awaitable, Callable

from . import ai
from .cases import Cases, node_from_item
from .pivots import PIVOTS, run_pivot
from .policy import check_query
from .search import Engine

# pivots utilisés automatiquement (GDELT, limité à 1 requête / 5 s, reste disponible à la main)
AUTO_PIVOTS = {"gleif_parents", "gleif_children", "gleif_match", "crt_subdomains", "ted_contracts", "sanctions",
               "sirene_match", "boamp_contracts", "wikidata_match", "wikidata_owners", "wikidata_children", "bodacc_notices",
               "accounts", "declarations", "hatvp_match", "workplaces", "person_mandates"}
EXPANDABLE = {"organization", "domain", "person"}  # « person » : responsables publics seulement, et leurs fonctions

Progress = Callable[[dict], Awaitable[None]]


async def _nop(_: dict) -> None:
    return None


def _root(question: str) -> dict:
    return {"id": "topic:" + hashlib.sha1(question.encode()).hexdigest()[:10], "type": "topic", "label": question,
            "source": "manual", "source_id": "", "url": "", "snippet": "Point de départ de l'exploration",
            "date": None, "country": None, "reliability": "unverified", "collected_at": "", "note": "", "x": 0, "y": 0}


def _rule_triage(nodes: list[dict], max_expand: int) -> dict[str, tuple[bool, bool]]:
    """Sans IA : on garde tout, on n'explore que les organisations et domaines, les premiers d'abord."""
    out, n_exp = {}, 0
    for n in nodes:
        exp = n["type"] in EXPANDABLE and n_exp < max_expand
        n_exp += exp
        out[n["id"]] = (True, exp)
    return out


async def explore(engine: Engine, cases: Cases, question: str, depth: int = 2, max_nodes: int = 60,
                  per_pivot: int = 6, use_ai: bool = True, progress: Progress = _nop,
                  read_web: bool = True, rounds: int = 3) -> dict:
    verdict = check_query(question)
    if not verdict.allowed:
        engine.store.audit("explore", question, [], 0, "refused")
        return {"refused": {"reason": verdict.reason, "alternative": verdict.alternative}}

    provider = await ai.get_provider(engine.store) if use_ai else None

    # mémoire : une exploration proche existe-t-elle déjà ? Son contexte sert de point de comparaison.
    previous = None
    for m in engine.memory.similar(question, kind="explore"):
        if cases.in_trash(m["case_id"]):
            continue
        try:
            previous = {**m, "case": cases.get(m["case_id"])}
            break
        except (KeyError, TypeError):  # dossier supprimé depuis
            continue

    case = cases.create(f"Exploration : {question}"[:80])
    root = _root(question)
    nodes: dict[str, dict] = {root["id"]: root}
    edges: dict[str, dict] = {}

    async def emit(message: str, new_nodes=(), new_edges=()):
        await progress({"case_id": case["id"], "message": message, "nodes": list(new_nodes),
                        "edges": list(new_edges), "count": len(nodes)})

    async def decide(cands: list[dict], max_expand: int) -> dict[str, tuple[bool, bool]]:
        if provider and cands:
            try:
                d = await ai.triage(provider, question, cands)
                for n in cands:  # un candidat oublié par l'IA est gardé sans être exploré
                    d.setdefault(n["id"], (True, False))
                if not any(exp for _, exp in d.values()):
                    # l'IA n'a rien désigné : on explore quand même les premières entités qu'elle a gardées
                    kept = [n for n in cands if d[n["id"]][0]]
                    for n in [n for n in kept if n["type"] in EXPANDABLE][:min(max_expand, 3)]:
                        d[n["id"]] = (True, True)
                return d
            except Exception as e:  # noqa: BLE001
                await emit(f"Tri IA indisponible ({e}), tri par règles.")
        return _rule_triage(cands, max_expand)

    await emit(f"Recherche initiale… (IA : {provider.name if provider else 'aucune, tri par règles'})", [root])
    if previous:
        await emit(f"Question proche déjà explorée il y a {previous['age_days']} j (« {previous['question']} », "
                   f"{len(previous['case']['nodes']) - 1} entités) : la nouvelle carte lui sera comparée.")

    # --- niveau 0 : recherche fédérée ---
    res = await engine.search(question, limit=15)
    seeds = [node_from_item(i) for i in res.items]
    for k, n in enumerate(seeds):
        ang = 2 * math.pi * k / max(len(seeds), 1)
        n["x"], n["y"] = 420 * math.cos(ang), 420 * math.sin(ang)
    decisions = await decide(seeds, max_expand=5)
    frontier = []
    added_n, added_e = [], []
    for n in seeds:
        keep, exp = decisions.get(n["id"], (False, False))
        if not keep:
            continue
        nodes[n["id"]] = n
        e = {"id": f"{root['id']}->{n['id']}", "source": root["id"], "target": n["id"], "label": "résultat pour",
             "origin": "source", "evidence_url": n["url"], "note": ""}
        edges[e["id"]] = e
        added_n.append(n)
        added_e.append(e)
        if exp and n["type"] in EXPANDABLE:
            frontier.append(n)
    await emit(f"{len(added_n)} entités retenues sur {len(seeds)} résultats, {len(frontier)} à explorer.", added_n, added_e)
    cases.save(case["id"], list(nodes.values()), list(edges.values()))

    # --- niveaux suivants : pivots ---
    pivot_cap = int(max_nodes * 0.75) if provider and rounds else max_nodes  # garde de la place pour les pistes de l'IA
    for level in range(1, depth + 1):
        if not frontier or len(nodes) >= pivot_cap:
            break
        jobs = []
        for n in frontier:
            if not check_query(n["label"]).allowed:
                continue
            for p in PIVOTS:
                if p.id in AUTO_PIVOTS and p.applies(n) and not (p.id == "gleif_match" and level > 1) \
                        and not (p.id == "accounts" and n["type"] != "person"):
                    jobs.append((n, p))
        await emit(f"Niveau {level} : {len(jobs)} pivots sur {len(frontier)} entités…")

        async def one(n, p):
            try:
                return n, p, await run_pivot(engine.store, engine.connectors, n, p.id, engine.embedder)
            except Exception as e:  # noqa: BLE001
                return n, p, e

        cands: list[dict] = []
        cand_edges: dict[str, list[dict]] = {}
        for fut in asyncio.as_completed([one(n, p) for n, p in jobs]):
            n, p, out = await fut
            if isinstance(out, Exception) or out.get("refused"):
                continue
            for nn, ee in list(zip(out["nodes"], out["edges"]))[:per_pivot]:
                if nn["id"] in nodes:  # entité déjà connue : on ajoute seulement le lien
                    if ee["id"] not in edges:
                        edges[ee["id"]] = ee
                        await emit(f"{p.label} : lien vers une entité connue", (), [ee])
                    continue
                if nn["id"] not in cand_edges:
                    cands.append(nn)
                cand_edges.setdefault(nn["id"], []).append(ee)

        room = pivot_cap - len(nodes)
        decisions = await decide(cands, max_expand=6)
        frontier, added_n, added_e = [], [], []
        for nn in cands:
            keep, exp = decisions.get(nn["id"], (False, False))
            if not keep or room <= 0:
                continue
            room -= 1
            nodes[nn["id"]] = nn
            added_n.append(nn)
            for ee in cand_edges[nn["id"]]:
                edges[ee["id"]] = ee
                added_e.append(ee)
            if exp and nn["type"] in EXPANDABLE:
                frontier.append(nn)
        await emit(f"Niveau {level} : {len(added_n)} nouvelles entités retenues sur {len(cands)} trouvées.", added_n, added_e)
        cases.save(case["id"], list(nodes.values()), list(edges.values()))

    # --- enquête autonome : hypothèses, puis recherches choisies par l'IA ---
    hypotheses: list[dict] = []
    asked = [question]
    for turn in range(1, rounds + 1 if provider else 1):
        if len(nodes) >= max_nodes or len(nodes) < 2:
            break
        try:
            plan = await ai.plan_next(provider, question, [n for n in nodes.values() if n is not root], list(edges.values()), asked)
        except Exception as e:  # noqa: BLE001
            await emit(f"Raisonnement de l'IA indisponible : {e}")
            break
        hypotheses = plan["hypotheses"] or hypotheses
        if not plan["queries"]:
            break
        await emit(f"Piste {turn} : " + " ; ".join(f"« {q['query']} »" + (f" ({q['why']})" if q["why"] else "") for q in plan["queries"]))
        asked += [q["query"] for q in plan["queries"]]
        found_ = await asyncio.gather(*(engine.search(q["query"], limit=8) for q in plan["queries"]), return_exceptions=True)
        cands, why = [], {}
        for q, r in zip(plan["queries"], found_):
            for it in [] if isinstance(r, BaseException) or r.refused else r.items:
                if it.uid not in nodes and it.uid not in why:
                    why[it.uid] = q
                    cands.append(node_from_item(it))
        decisions = await decide(cands, max_expand=0)
        added_n, added_e = [], []
        for nn in cands:
            if not decisions.get(nn["id"], (False, False))[0] or len(nodes) >= max_nodes:
                continue
            ang = 2 * math.pi * len(added_n) / 12
            nn["x"], nn["y"] = (700 + 160 * turn) * math.cos(ang), (700 + 160 * turn) * math.sin(ang)
            nodes[nn["id"]] = nn
            e = {"id": f"{root['id']}->{nn['id']}", "source": root["id"], "target": nn["id"], "label": f"piste : {why[nn['id']]['query']}"[:60],
                 "origin": "source", "evidence_url": nn["url"], "note": why[nn["id"]]["why"]}
            edges[e["id"]] = e
            added_n.append(nn)
            added_e.append(e)
        await emit(f"Piste {turn} : {len(added_n)} nouvelles entités retenues sur {len(cands)}.", added_n, added_e)
        cases.save(case["id"], list(nodes.values()), list(edges.values()))

    # découverte de liens entre entités de sources différentes
    from .links import discover
    from .web import WebReader
    await emit("Recherche de liens entre les sources, lecture des pages publiques…")
    reader = WebReader() if read_web else None
    try:
        found = [e for e in await discover(list(nodes.values()), list(edges.values()), provider, engine.embedder,
                                           reader=reader, progress=lambda m: emit(m))
                 if e["id"] not in edges]
        for e in found:
            edges[e["id"]] = e
        await emit(f"{len(found)} liens trouvés entre sources (à vérifier).", (), found)
    except Exception as e:  # noqa: BLE001
        await emit(f"Recherche de liens impossible : {e}")
    finally:
        if reader:
            await reader.client.aclose()

    # comparaison avec l'exploration précédente
    diff = None
    if previous:
        before = {n["id"]: n for n in previous["case"]["nodes"] if n["type"] != "topic"}
        now_ = {k: n for k, n in nodes.items() if n["type"] != "topic"}
        for k, n in now_.items():
            n["is_new"] = k not in before
        diff = {"previous_case_id": previous["case_id"], "previous_date": previous["ts"][:10],
                "previous_question": previous["question"],
                "new": [now_[k]["label"] for k in now_ if k not in before],
                "gone": [before[k]["label"] for k in before if k not in now_],
                "kept": sum(1 for k in now_ if k in before)}
        await emit(f"Comparaison avec le {diff['previous_date']} : {len(diff['new'])} nouvelles entités, "
                   f"{len(diff['gone'])} absentes cette fois, {diff['kept']} retrouvées.")

    summary = None
    if provider and len(nodes) > 1:
        await emit("Rédaction de la synthèse sourcée…")
        try:
            summary = await ai.synthesize(provider, question, [n for n in nodes.values() if n is not root],
                                          list(edges.values()),
                                          previous={"date": diff["previous_date"], "summary": previous["case"].get("summary"),
                                                    "new": diff["new"], "gone": diff["gone"]} if diff else None,
                                          hypotheses=hypotheses)
        except Exception as e:  # noqa: BLE001
            summary = f"*Synthèse indisponible : {e}*"
    saved = cases.save(case["id"], list(nodes.values()), list(edges.values()), summary=summary, diff=diff)
    engine.memory.record("explore", question, [k for k in nodes if k != root["id"]], case["id"], summary)
    engine.store.audit("explore", question, sorted({n["source"] for n in nodes.values()} - {"manual"}),
                       len(nodes) - 1, "ok")
    await emit("Exploration terminée.")
    return {"case": saved, "refused": None, "ai": provider.name if provider else None}
