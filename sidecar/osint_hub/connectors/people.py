"""Personnes ayant un rôle public : uniquement leurs fonctions, avec la source.

Jamais repris, même quand la source les publie : naissance, famille, résidence, photo, réseaux sociaux.
Une personne sans mandat ni fonction publique recensée ne donne aucun résultat.
"""
from __future__ import annotations

import asyncio
import csv
import io
import time

from ..links import norm_name
from ..models import ConnectorMeta, Item
from .open_data import LO, TextConnector, Wikidata, _join

MANDATES = {"depute": "Assemblée nationale", "senateur": "Sénat", "europe": "Parlement européen", "gouvernement": "Gouvernement",
            "president": "Présidence de la République", "region": "région", "departement": "département", "commune": "commune",
            "epci": "intercommunalité", "ctsp": "collectivité à statut particulier"}


class Hatvp(TextConnector):
    """Responsables publics français soumis à déclaration (élus, ministres, dirigeants d'organismes publics)."""
    meta = ConnectorMeta(
        name="hatvp", label="HATVP (responsables publics FR)", homepage="https://www.hatvp.fr", license=LO,
        reliability="official", purpose="public-office", entity_types=("person",), rate_limit_per_sec=1,
        quota="liste officielle, relue une fois par jour")
    URL = "https://www.hatvp.fr/livraison/opendata/liste.csv"

    def __init__(self, client=None):
        super().__init__(client)
        self._people: list[Item] = []
        self._read_at = 0.0
        self._lock = asyncio.Lock()

    @staticmethod
    def parse(text: str) -> list[Item]:
        people: dict[str, list[dict]] = {}
        for r in csv.DictReader(io.StringIO(text), delimiter=";"):
            if r.get("url_dossier") and r.get("nom") and r.get("qualite"):
                people.setdefault(r["url_dossier"], []).append(r)
        out = []
        for path, rows in people.items():
            rows.sort(key=lambda r: r.get("date_publication") or r.get("date_depot") or "", reverse=True)
            out.append(Item(
                source="hatvp", source_id=path.rsplit("/", 1)[-1], title=f"{rows[0]['prenom']} {rows[0]['nom']}".strip(),
                url="https://www.hatvp.fr" + path, entity_type="person", country="FR",
                snippet=_join(*list(dict.fromkeys(r["qualite"] for r in rows))[:5],
                              ", ".join(dict.fromkeys(MANDATES[r["type_mandat"]] for r in rows if r.get("type_mandat") in MANDATES)),
                              "déclarations consultables" if any(r.get("statut_publication") == "Livrée" for r in rows) else ""),
                date=next((r["date_publication"] for r in rows if r.get("date_publication")), None)))
        return out

    async def _load(self) -> list[Item]:
        async with self._lock:
            if not self._people or time.monotonic() - self._read_at > 86400:
                r = await self._get(self.URL)
                self._people = self.parse(r.content.decode("utf-8-sig"))
                self._read_at = time.monotonic()
            return self._people

    async def search_text(self, q: str, limit: int) -> list[Item]:
        words = set(norm_name(q).split())
        if not words:
            return []
        hits = [(words <= set(norm_name(i.title).split()), i) for i in await self._load()
                if words <= set(norm_name(f"{i.title} {i.snippet}").split())]
        return [i for _, i in sorted(hits, key=lambda h: not h[0])[:limit]]


class PublicFigures(Wikidata):
    """Personnes dont Wikidata recense une fonction occupée (P39) : élus, ministres, dirigeants, diplomates…"""
    meta = ConnectorMeta(
        name="publicfigures", label="Fonctions publiques (Wikidata)", homepage="https://www.wikidata.org", license="CC0",
        reliability="community", purpose="public-office", entity_types=("person",), rate_limit_per_sec=4)

    @staticmethod
    def _year(claim: dict, prop: str) -> str:
        v = (((claim.get("qualifiers") or {}).get(prop) or [{}])[0].get("datavalue") or {}).get("value") or {}
        return v.get("time", "")[1:5]

    async def _items(self, ids: list[str]) -> list[Item]:
        def text(e, k):
            d = e.get(k) or {}
            return (d.get("fr") or d.get("mul") or d.get("en") or {}).get("value", "")
        held = {}
        for q, e in (await self._entities(ids)).items():
            jobs = [(c["mainsnak"]["datavalue"]["value"]["id"], self._year(c, "P580"), self._year(c, "P582"))
                    for c in (e.get("claims") or {}).get("P39", [])
                    if c.get("rank") != "deprecated" and (c.get("mainsnak") or {}).get("datavalue")]
            if "Q5" in self._values(e, "P31") and jobs and text(e, "labels"):
                held[q] = (e, sorted(jobs, key=lambda j: (not j[2], j[2] or j[1]), reverse=True)[:5])
        names = await self._entities(list(dict.fromkeys(j[0] for _, jobs in held.values() for j in jobs)))
        out = []
        for q in (i for i in ids if i in held):
            e, jobs = held[q]
            roles = [text(names.get(j, {}), "labels") + (f" ({a or '?'}-{b})" if b else f" (depuis {a})" if a else "")
                     for j, a, b in jobs if text(names.get(j, {}), "labels")]
            if roles:
                out.append(Item(source="publicfigures", source_id=q, title=text(e, "labels"), entity_type="person",
                                url=f"https://www.wikidata.org/wiki/{q}", reliability="community", snippet=_join(*roles)))
        return out
