"""Pivots : à partir d'un nœud de la carte, lancer une recherche liée et renvoyer de nouveaux nœuds reliés.

Chaque pivot passe par le garde-fou de périmètre et est inscrit au journal d'audit.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Awaitable, Callable

from .cases import node_from_item
from .connectors.base import Connector
from .models import Item
from .policy import check_query
from .store import Store


@dataclass
class Pivot:
    id: str
    label: str
    connector: str
    edge_label: str
    applies: Callable[[dict], bool]
    run: Callable[[Connector, dict], Awaitable[list[Item]]]
    outward: bool = True  # True : nœud → nouveau ; False : nouveau → nœud
    origin: str = "source"  # "source" : lien établi par la source ; "suggested" : correspondance à valider


def _siren(n: dict) -> str | None:
    if n.get("source") == "sirene":
        return n.get("source_id")
    m = re.search(r"\bSIREN (\d{9})\b", n.get("snippet") or "")
    return m.group(1) if m else None


def _is(*types: str) -> Callable[[dict], bool]:
    return lambda n: n.get("type") in types


PIVOTS: list[Pivot] = [
    Pivot("gleif_parents", "Maison mère (GLEIF)", "gleif", "filiale de",
          lambda n: n.get("source") == "gleif", lambda c, n: c.parents(n["source_id"]), outward=True),
    Pivot("gleif_children", "Filiales directes (GLEIF)", "gleif", "filiale de",
          lambda n: n.get("source") == "gleif", lambda c, n: c.children(n["source_id"]), outward=False),
    Pivot("gleif_match", "Identifier l'entité (LEI)", "gleif", "correspond peut-être à",
          lambda n: n.get("type") in ("organization", "sanction") and n.get("source") != "gleif",
          lambda c, n: c.search_live(n["label"], limit=5), origin="suggested"),
    Pivot("crt_subdomains", "Certificats et sous-domaines (crt.sh)", "crtsh", "sous-domaine de",
          _is("domain"), lambda c, n: c.search_live(n["label"].split(":")[-1], limit=40), outward=False),
    Pivot("ted_contracts", "Marchés publics (TED)", "ted", "mentionné dans",
          _is("organization"), lambda c, n: c.search_live(n["label"], limit=15)),
    Pivot("sanctions", "Listes de sanctions (OpenSanctions)", "opensanctions", "correspond peut-être à",
          _is("organization"), lambda c, n: c.search_live(n["label"], limit=10), origin="suggested"),
    Pivot("sirene_match", "Identifier au registre français (SIRENE)", "sirene", "correspond peut-être à",
          lambda n: n.get("type") == "organization" and n.get("source") != "sirene"
          and (n.get("country") in (None, "FR")), lambda c, n: c.search_live(n["label"], limit=5), origin="suggested"),
    Pivot("boamp_contracts", "Marchés publics français (BOAMP)", "boamp", "acheteur ou attributaire de",
          _is("organization"), lambda c, n: c.by_party(n["label"].split(" (")[0], limit=15)),
    Pivot("wayback", "Historique du site (Wayback Machine)", "wayback", "archive de",
          _is("domain"), lambda c, n: c.search_live(n["label"], limit=12), outward=False),
    Pivot("wikidata_match", "Identifier dans Wikidata (LEI, SIREN, site)", "wikidata", "correspond peut-être à",
          lambda n: n.get("type") == "organization" and n.get("source") != "wikidata",
          lambda c, n: c.search_live(n["label"].split(" (")[0], limit=4), origin="suggested"),
    Pivot("wikidata_owners", "Maison mère et propriétaires (Wikidata)", "wikidata", "détenu par",
          lambda n: n.get("source") == "wikidata" and n.get("type") == "organization",
          lambda c, n: c.related(n["source_id"], ("P749", "P127"))),
    Pivot("wikidata_children", "Filiales (Wikidata)", "wikidata", "filiale de",
          lambda n: n.get("source") == "wikidata" and n.get("type") == "organization",
          lambda c, n: c.related(n["source_id"], ("P355",)), outward=False),
    Pivot("bodacc_notices", "Annonces légales (BODACC, par SIREN)", "bodacc", "visé par l'annonce",
          lambda n: n.get("type") == "organization" and _siren(n) is not None,
          lambda c, n: c.by_siren(_siren(n), limit=15)),
    Pivot("us_contracts", "Contrats fédéraux américains (USAspending)", "usaspending", "attributaire probable de",
          _is("organization"), lambda c, n: c.by_recipient(n["label"].split(" (")[0], limit=10), origin="suggested"),
    Pivot("eu_projects", "Projets de recherche européens (CORDIS)", "cordis", "mentionné dans",
          _is("organization"), lambda c, n: c.search_live(n["label"].split(" (")[0], limit=10)),
    Pivot("cves", "Vulnérabilités publiées (NVD)", "nvd", "peut-être concerné par",
          _is("organization"), lambda c, n: c.search_live(n["label"].split(" (")[0], limit=10), origin="suggested"),
    Pivot("accounts", "Comptes publics sur les réseaux (Wikidata)", "wikidata", "compte de",
          lambda n: n.get("source") in ("wikidata", "publicfigures") and n.get("type") in ("organization", "person"),
          lambda c, n: c.accounts_of(n["source_id"], n["label"], n["source"]), outward=False),
    Pivot("declarations", "Déclarations d'intérêts et de patrimoine (HATVP)", "hatvp", "a déclaré",
          lambda n: n.get("type") == "person" and n.get("source") == "hatvp", lambda c, n: c.declarations(n["source_id"])),
    Pivot("hatvp_match", "Mandats français et déclarations (HATVP)", "hatvp", "correspond peut-être à",
          lambda n: n.get("type") == "person" and n.get("source") == "publicfigures",
          lambda c, n: c.search_live(n["label"], limit=3), origin="suggested"),
    Pivot("workplaces", "Organisations où cette personne exerce (Wikidata)", "wikidata", "exerce ou a exercé à",
          lambda n: n.get("type") == "person" and n.get("source") == "publicfigures", lambda c, n: c.workplaces(n["source_id"])),
    Pivot("official_texts", "Textes officiels américains qui la citent", "fedregister", "cité dans",
          _is("person"), lambda c, n: c.search_live(n["label"], limit=8)),
    Pivot("publications", "Ouvrages et articles sur cette personne (Crossref)", "crossref", "sujet possible de",
          _is("person"), lambda c, n: c.search_live(n["label"], limit=10), origin="suggested"),
    Pivot("person_mandates", "Sociétés dirigées (SIRENE, homonymes possibles)", "sirene", "dirige peut-être",
          lambda n: n.get("type") == "person" and n.get("source") in ("hatvp", "publicfigures"),
          lambda c, n: c.led_by(n["label"]), origin="suggested"),
    Pivot("gdelt_news", "Actualités (GDELT)", "gdelt", "cité dans",
          _is("organization", "domain", "topic", "contract", "person"), lambda c, n: c.search_live(f'"{n["label"]}"', limit=15)),
]


def available(node: dict) -> list[dict]:
    return [{"id": p.id, "label": p.label} for p in PIVOTS if p.applies(node)]


async def run_pivot(store: Store, connectors: dict[str, Connector], node: dict, pivot_id: str,
                    embedder=None) -> dict:
    p = next((p for p in PIVOTS if p.id == pivot_id), None)
    if not p or not p.applies(node):
        raise ValueError(f"pivot {pivot_id} non applicable à ce nœud")
    verdict = check_query(node["label"])
    if not verdict.allowed:
        store.audit("pivot", f"{pivot_id}: {node['label']}", [], 0, "refused")
        return {"nodes": [], "edges": [], "refused": {"reason": verdict.reason, "alternative": verdict.alternative}}
    try:
        items = await p.run(connectors[p.connector], node)
    except Exception as e:
        store.audit("pivot", f"{pivot_id}: {node['label']}", [p.connector], 0, "error")
        raise RuntimeError(f"{p.label} : {e}") from e
    items = [i for i in items if i.uid != node["id"]]
    if items and embedder:
        store.upsert(items, embedder.embed([f"{i.title} {i.snippet}" for i in items]))
    store.audit("pivot", f"{pivot_id}: {node['label']}", [p.connector], len(items), "ok")

    # disposition en éventail autour du nœud de départ ; le front peut ensuite déplacer
    import math
    x0, y0, n = node.get("x", 0), node.get("y", 0), max(len(items), 1)
    radius = 220 + 8 * n
    nodes, edges = [], []
    for k, it in enumerate(items):
        ang = 2 * math.pi * k / n
        nodes.append(node_from_item(it, x0 + radius * math.cos(ang), y0 + radius * math.sin(ang)))
        a, b = (node["id"], it.uid) if p.outward else (it.uid, node["id"])
        if p.id == "gleif_parents":  # le nœud est la filiale de son parent
            a, b = node["id"], it.uid
        edges.append({"id": f"{a}->{b}:{p.id}", "source": a, "target": b, "label": p.edge_label,
                      "origin": p.origin, "evidence_url": it.url, "note": ""})
    return {"nodes": nodes, "edges": edges, "refused": None}
