"""Personnes ayant un rôle public : uniquement leurs fonctions, avec la source.

Jamais repris, même quand la source les publie : naissance, famille, résidence, photo.
Les comptes publics ne sont donnés que pour une personne à fonction publique, par le lien que Wikidata établit : aucun
pseudo n'est cherché ni deviné sur les réseaux.
Une personne sans mandat ni fonction publique recensée ne donne aucun résultat.
"""
from __future__ import annotations

import asyncio
import csv
import io
import time
from urllib.parse import quote

from ..links import norm_name
from ..models import ConnectorMeta, Item
from .open_data import LO, TextConnector, Wikidata, _join, accounts

MANDATES = {"depute": "Assemblée nationale", "senateur": "Sénat", "europe": "Parlement européen", "gouvernement": "Gouvernement",
            "president": "Présidence de la République", "region": "région", "departement": "département", "commune": "commune",
            "epci": "intercommunalité", "ctsp": "collectivité à statut particulier"}


DECLARATIONS = {"di": "Déclaration d'intérêts", "dia": "Déclaration d'intérêts et d'activités", "dim": "Déclaration d'intérêts modifiée",
                "diam": "Déclaration d'intérêts et d'activités modifiée", "dsp": "Déclaration de situation patrimoniale",
                "dspm": "Déclaration de situation patrimoniale modifiée", "dspfm": "Déclaration patrimoniale de fin de mandat",
                "appreciation": "Appréciation de la Haute Autorité"}


class Hatvp(TextConnector):
    """Responsables publics français soumis à déclaration (élus, ministres, dirigeants d'organismes publics)."""
    meta = ConnectorMeta(
        name="hatvp", label="HATVP (responsables publics FR)", homepage="https://www.hatvp.fr", license=LO,
        reliability="official", purpose="public-office", entity_types=("person", "document"), rate_limit_per_sec=1,
        quota="liste officielle, relue une fois par jour")
    URL = "https://www.hatvp.fr/livraison/opendata/liste.csv"
    PATIENCE = 15  # secondes d'attente au tout premier usage

    def __init__(self, client=None):
        super().__init__(client)
        self._people: list[Item] = []
        self._docs: dict[str, list[Item]] = {}
        self._read_at = 0.0
        self._task: asyncio.Task | None = None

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

    @staticmethod
    def documents(text: str) -> dict[str, list[Item]]:
        """Déclarations mises en ligne par la HATVP elle-même. Celles à consulter en préfecture n'ont pas de fichier : absentes."""
        out: dict[str, list[Item]] = {}
        for r in csv.DictReader(io.StringIO(text), delimiter=";"):
            name = r.get("nom_fichier") or ""
            if r.get("statut_publication") == "Livrée" and name.endswith(".pdf") and "/" not in name:
                slug = r["url_dossier"].rsplit("/", 1)[-1]
                out.setdefault(slug, []).append(Item(
                    source="hatvp", source_id=name, title=f"{DECLARATIONS.get(r['type_document'], 'Déclaration')} : {r['prenom']} {r['nom']}",
                    url="https://www.hatvp.fr/livraison/dossiers/" + name, entity_type="document", country="FR",
                    snippet=_join(r["qualite"], f"déposée le {r['date_depot']}" if r.get("date_depot") else ""),
                    date=r.get("date_publication") or None))
        return out

    async def declarations(self, slug: str) -> list[Item]:
        await self._load()
        return sorted(self._docs.get(slug, []), key=lambda i: i.date or "", reverse=True)

    @staticmethod
    def cache():
        from ..store import default_db_path
        return default_db_path().parent / "hatvp.csv"

    def _use(self, data: bytes) -> None:
        text = data.decode("utf-8-sig")
        self._people, self._docs = self.parse(text), self.documents(text)

    async def _download(self) -> None:
        r = await self._get(self.URL, timeout=180)
        self._use(r.content)
        self._read_at = time.time()
        try:
            tmp = self.cache().with_suffix(".part")
            tmp.write_bytes(r.content)
            tmp.replace(self.cache())
        except OSError:  # disque plein ou protégé : la liste reste en mémoire
            pass

    async def _load(self) -> list[Item]:
        """3,5 Mo parfois lents (30 s) : le téléchargement survit à l'abandon d'une recherche, et la liste est gardée sur le disque."""
        if not self._people and self.cache().is_file():
            try:
                self._use(self.cache().read_bytes())
                self._read_at = self.cache().stat().st_mtime
            except (OSError, ValueError, KeyError):
                self._people, self._docs = [], {}
        if time.time() - self._read_at > 86400 and (self._task is None or self._task.done()):
            self._task = asyncio.create_task(self._download())
            self._task.add_done_callback(lambda t: t.cancelled() or t.exception())
        if not self._people:
            done, _ = await asyncio.wait({self._task}, timeout=self.PATIENCE)
            if not done:
                raise TimeoutError("La liste de la HATVP se télécharge (premier usage) : relancez la recherche dans un instant.")
            self._task.result()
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
        reliability="community", purpose="public-office", entity_types=("person", "account", "document"), rate_limit_per_sec=4)

    @staticmethod
    def _year(claim: dict, prop: str) -> str:
        v = (((claim.get("qualifiers") or {}).get(prop) or [{}])[0].get("datavalue") or {}).get("value") or {}
        return v.get("time", "")[1:5]

    async def _items(self, ids: list[str], query: str = "") -> list[Item]:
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
        want = set(norm_name(query).split())
        star = next((i for i in out if len(want) > 1 and want <= set(norm_name(i.title).split())), None)
        if not star:
            return out
        e = held[star.source_id][0]
        wiki = next(((k, v) for k in ("frwiki", "enwiki") if (v := (e.get("sitelinks") or {}).get(k))), None)
        page = [Item(source="publicfigures", source_id=f"{star.source_id}:{wiki[0]}", title=f"{star.title} · Wikipédia", entity_type="document",
                     url=f"https://{wiki[0][:2]}.wikipedia.org/wiki/{quote(wiki[1]['title'].replace(' ', '_'))}", reliability="community",
                     snippet="Article d'encyclopédie, avec ses propres sources à vérifier")] if wiki else []
        return out + page + accounts(e, star.title, self.meta.name)
