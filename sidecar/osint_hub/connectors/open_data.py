"""Connecteurs de la phase 3 : registres, financements, réglementation, recherche et vulnérabilités.

Tous interrogent une API publique officielle ou communautaire, sans clé. Règles de minimisation :
- BODACC : les annonces concernant une personne physique (commerçant, procédure personnelle) sont écartées ;
- Journal officiel des associations : ni adresse (parfois un domicile) ni nom de personne ;
- Wikidata : les fiches de personnes sont écartées ;
- Crossref et ClinicalTrials.gov : les auteurs et investigateurs ne sont pas repris.
"""
from __future__ import annotations

import asyncio
import html
import json
import re

from ..models import ConnectorMeta, Item
from .base import Connector
from .sources import CrtSh

LO = "Licence Ouverte 2.0"
PUBLIC_US = "Domaine public (gouvernement des États-Unis)"


def _clean(s, n: int = 220) -> str:
    t = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", str(s or ""))).split())
    return t if len(t) <= n else t[:n - 1].rstrip() + "…"


def _join(*parts) -> str:
    return " · ".join(str(p) for p in parts if p)


def _amount(v, cur: str) -> str:
    try:
        return f"{float(v):,.0f} {cur}".replace(",", " ")
    except (TypeError, ValueError):
        return ""


class TextConnector(Connector):
    """Source interrogée par mots : un nom de domaine n'y donne que du bruit, on ne l'interroge donc pas."""

    async def search_live(self, query: str, limit: int = 20) -> list[Item]:
        q = query.strip().strip('"')
        if not q or CrtSh.looks_like_domain(q.lower()):
            return []
        return await self.search_text(q, limit)

    async def search_text(self, q: str, limit: int) -> list[Item]:
        raise NotImplementedError


class Bodacc(TextConnector):
    """Annonces civiles et commerciales : créations, ventes, procédures collectives, comptes déposés."""
    meta = ConnectorMeta(
        name="bodacc", label="BODACC (annonces légales FR)", homepage="https://www.bodacc.fr",
        license=LO, reliability="official", purpose="company-registry", entity_types=("document",), rate_limit_per_sec=3)
    URL = "https://bodacc-datadila.opendatasoft.com/api/explore/v2.1/catalog/datasets/annonces-commerciales/records"

    @staticmethod
    def _legal_persons_only(raw) -> bool:
        try:
            p = json.loads(raw or "")["personne"]
        except (ValueError, KeyError, TypeError):
            return False  # dans le doute, on écarte
        people = p if isinstance(p, list) else [p]
        return bool(people) and all(isinstance(x, dict) and x.get("typePersonne") == "pm" for x in people)

    @classmethod
    def to_item(cls, r: dict) -> Item | None:
        if not cls._legal_persons_only(r.get("listepersonnes")):
            return None
        sirens = sorted({x.replace(" ", "") for x in r.get("registre") or []})
        detail = ""
        try:
            j = json.loads(r.get("jugement") or "null")
            detail = (j or {}).get("nature") or ""
        except (ValueError, AttributeError):
            pass
        return Item(
            source="bodacc", source_id=r["id"], title=f"{r.get('familleavis_lib') or 'Annonce'} : {_clean(r.get('commercant'), 120)}",
            url=f"https://www.bodacc.fr/pages/annonces-commerciales-detail/?q.id=id:{r['id']}", entity_type="document",
            snippet=_join(f"SIREN {', '.join(sirens)}" if sirens else "", detail, r.get("tribunal"), r.get("ville")),
            date=r.get("dateparution"), country="FR")

    async def _where(self, where: str, limit: int) -> list[Item]:
        r = await self._get(self.URL, params={"where": where, "limit": min(limit * 2, 100), "order_by": "dateparution desc"})
        return [i for i in map(self.to_item, r.json().get("results", [])) if i][:limit]

    async def search_text(self, q: str, limit: int) -> list[Item]:
        q = q.replace('"', " ").replace("\\", " ")
        return await self._where(f'search(commercant, "{q}")' if not q.isdigit() else f'registre = "{q}"', limit)

    async def by_siren(self, siren: str, limit: int = 15) -> list[Item]:
        return await self._where(f'registre = "{siren}"', limit) if re.fullmatch(r"\d{9}", siren) else []


class Associations(TextConnector):
    """Journal officiel des associations et fondations d'entreprise (DILA)."""
    meta = ConnectorMeta(
        name="associations", label="Journal officiel des associations", homepage="https://www.journal-officiel.gouv.fr/pages/associations/",
        license=LO, reliability="official", purpose="company-registry", entity_types=("organization",), rate_limit_per_sec=3)
    URL = "https://journal-officiel-datadila.opendatasoft.com/api/explore/v2.1/catalog/datasets/jo_associations/records"

    @staticmethod
    def to_item(r: dict) -> Item | None:
        title = _clean(r.get("titre"), 160).rstrip(".")
        if not title:
            return None
        rna = r.get("numero_rna") or ""
        return Item(
            source="associations", source_id=str(r["id"]), title=title,
            url=f"https://www.journal-officiel.gouv.fr/pages/associations-detail-annonce/?q.id=id:{r['id']}",
            entity_type="organization",
            snippet=_join(f"RNA {rna}" if re.fullmatch(r"W\d{9}", rna) else "", f"avis de {(r.get('typeavis') or 'publication').lower()}",
                          r.get("commune_actuelle"), r.get("departement_libelle"), _clean(r.get("objet"), 160)),
            date=r.get("dateparution"), country="FR")

    async def search_text(self, q: str, limit: int) -> list[Item]:
        q = q.replace('"', " ").replace("\\", " ")
        r = await self._get(self.URL, params={"where": f'search(titre, "{q}")', "limit": min(limit, 100),
                                              "order_by": "dateparution desc"})
        return [i for i in map(self.to_item, r.json().get("results", [])) if i]


# Comptes publics recensés par Wikidata : propriété → réseau et adresse du profil. On cite le lien, on ne lit pas la page.
NETWORKS = {
    "P2002": ("X", "https://x.com/{}"), "P2003": ("Instagram", "https://www.instagram.com/{}/"),
    "P2013": ("Facebook", "https://www.facebook.com/{}"), "P2397": ("YouTube", "https://www.youtube.com/channel/{}"),
    "P7085": ("TikTok", "https://www.tiktok.com/@{}"), "P12361": ("Bluesky", "https://bsky.app/profile/{}"),
    "P11892": ("Threads", "https://www.threads.net/@{}"), "P3789": ("Telegram", "https://t.me/{}"),
    "P4264": ("LinkedIn", "https://www.linkedin.com/company/{}"), "P6634": ("LinkedIn", "https://www.linkedin.com/in/{}"),
    "P4033": ("Mastodon", "")}


def accounts(e: dict, name: str, source: str) -> list[Item]:
    """Comptes encore actifs d'une organisation ou d'une personnalité, tels que Wikidata les relie à elle."""
    out = []
    for prop, (net, pattern) in NETWORKS.items():
        claims = [c for c in (e.get("claims") or {}).get(prop, [])
                  if c.get("rank") != "deprecated" and "P582" not in (c.get("qualifiers") or {})]
        for c in sorted(claims, key=lambda c: c.get("rank") != "preferred")[:2]:
            h = ((c.get("mainsnak") or {}).get("datavalue") or {}).get("value")
            if not isinstance(h, str) or not re.fullmatch(r"[\w.%-]{1,100}" if pattern else r"[\w.-]{1,60}@[\w.-]{3,80}", h):
                continue
            url = pattern.format(h) if pattern else "https://{1}/@{0}".format(*h.split("@"))
            shown = net if prop == "P2397" or (prop == "P2013" and h.isdigit()) else f"{net} : @{h}"
            out.append(Item(source=source, source_id=f"{e['id']}:{prop}:{h}", title=f"{name} · {shown}", url=url, entity_type="account",
                            snippet=f"Compte {net} relié à {name} par Wikidata (wikidata.org/wiki/{e['id']})", reliability="community"))
    return out


class Wikidata(TextConnector):
    """Base de connaissances libre. Donne LEI, SIREN et site officiel : un pont entre les autres registres."""
    meta = ConnectorMeta(
        name="wikidata", label="Wikidata", homepage="https://www.wikidata.org", license="CC0",
        reliability="community", purpose="knowledge-base", entity_types=("organization", "topic", "account"), rate_limit_per_sec=4)
    API = "https://www.wikidata.org/w/api.php"
    HUMAN = {"Q5", "Q15632617", "Q101352", "Q202444"}  # personne, personnage, nom de famille, prénom
    ORG_PROPS = {"P1278", "P1616", "P159", "P452", "P749", "P355", "P1454", "P1128", "P2139", "P6782"}

    @staticmethod
    def _values(e: dict, prop: str) -> list:
        out = []
        for c in (e.get("claims") or {}).get(prop, []):
            v = ((c.get("mainsnak") or {}).get("datavalue") or {}).get("value")
            if v is not None and c.get("rank") != "deprecated":
                out.append(v["id"] if isinstance(v, dict) and "id" in v else v)
        return out

    @classmethod
    def to_item(cls, e: dict) -> Item | None:
        def text(k):
            d = e.get(k) or {}
            return (d.get("fr") or d.get("mul") or d.get("en") or {}).get("value", "")
        if "missing" in e or set(cls._values(e, "P31")) & cls.HUMAN or not text("labels"):
            return None
        site = next(iter(cls._values(e, "P856")), "")
        siren = str(next(iter(cls._values(e, "P1616")), "")).replace(" ", "")
        lei = next(iter(cls._values(e, "P1278")), "")
        ror = next(iter(cls._values(e, "P6782")), "")
        born = next(iter(cls._values(e, "P571")), None)
        year = born["time"][1:5] if isinstance(born, dict) and born.get("precision", 0) >= 9 else ""
        return Item(
            source="wikidata", source_id=e["id"], title=text("labels"), url=f"https://www.wikidata.org/wiki/{e['id']}",
            entity_type="organization" if cls.ORG_PROPS & set(e.get("claims") or {}) else "topic", reliability="community",
            snippet=_join(text("descriptions"), f"LEI {lei}" if lei else "", f"SIREN {siren}" if siren else "",
                          f"ROR {ror}" if ror else "", f"créé en {year}" if year else "", f"site {site}" if site else ""))

    async def _api(self, **params) -> dict:
        """Wikidata surchargé répond « 200 » avec une erreur dans le JSON : à ne pas confondre avec « aucun résultat »."""
        for wait in (0.7, 1.5, None):
            data = (await self._get(self.API, params={**params, "format": "json"})).json()
            if "error" not in data:
                return data
            if wait is None:
                raise RuntimeError(f"Wikidata est surchargé, réessayez dans un instant ({data['error'].get('code', '')})")
            await asyncio.sleep(wait)
        return {}

    async def _entities(self, ids: list[str]) -> dict[str, dict]:
        if not ids:
            return {}
        r = await self._api(action="wbgetentities", ids="|".join(ids[:50]), props="claims|labels|descriptions|sitelinks", languages="fr|en|mul",
                            sitefilter="frwiki|enwiki")
        return r.get("entities") or {}

    async def _items(self, ids: list[str], query: str = "") -> list[Item]:
        """Avec `query`, les comptes publics de l'entité qui porte exactement ce nom sont ajoutés."""
        ents = await self._entities(ids)
        out = [i for i in (self.to_item(ents[q]) for q in ids if q in ents) if i]
        exact = next((i for i in out if query and i.entity_type == "organization" and i.title.lower() == query.lower()), None)
        return out + (accounts(ents[exact.source_id], exact.title, self.meta.name) if exact else [])

    async def accounts_of(self, qid: str, name: str, source: str) -> list[Item]:
        e = (await self._entities([qid])).get(qid)
        return accounts(e, name, source) if e else []

    async def workplaces(self, qid: str) -> list[Item]:
        """Organisations où un responsable public exerce ou a exercé (employeur, conseil d'administration, organisme dirigé)."""
        e = (await self._entities([qid])).get(qid) or {}
        ids = [v for p in ("P108", "P3320") for v in self._values(e, p) if isinstance(v, str)]
        for c in (e.get("claims") or {}).get("P39", []):
            for prop in ("P2389", "P642"):
                ids += [((q.get("datavalue") or {}).get("value") or {}).get("id") for q in (c.get("qualifiers") or {}).get(prop, [])]
        return [i for i in await self._items([i for i in dict.fromkeys(ids) if i][:20]) if i.entity_type == "organization"]

    async def search_text(self, q: str, limit: int) -> list[Item]:
        r = await self._api(action="wbsearchentities", search=q, language="fr", uselang="fr", limit=min(limit, 10))
        return await self._items([x["id"] for x in r.get("search", [])], q)

    async def get_item(self, source_id: str) -> Item | None:
        return next(iter(await self._items([source_id])), None)

    async def related(self, qid: str, props: tuple[str, ...], limit: int = 20) -> list[Item]:
        """Entités reliées par une propriété (P749 maison mère, P127 propriétaire, P355 filiale)."""
        e = (await self._entities([qid])).get(qid) or {}
        ids = list(dict.fromkeys(v for p in props for v in self._values(e, p) if isinstance(v, str)))
        return await self._items(ids[:limit])


class Ror(TextConnector):
    """Registre mondial des organismes de recherche (universités, laboratoires, agences)."""
    meta = ConnectorMeta(
        name="ror", label="ROR (organismes de recherche)", homepage="https://ror.org", license="CC0",
        reliability="official", purpose="organization-registry", entity_types=("organization",), rate_limit_per_sec=4)

    @staticmethod
    def to_item(r: dict) -> Item:
        names = r.get("names") or []
        title = next((n["value"] for n in names if "ror_display" in n.get("types", [])), names[0]["value"] if names else r["id"])
        acr = next((n["value"] for n in names if "acronym" in n.get("types", [])), "")
        geo = ((r.get("locations") or [{}])[0]).get("geonames_details") or {}
        site = next((x["value"] for x in r.get("links") or [] if x.get("type") == "website"), "")
        rid = r["id"].rsplit("/", 1)[-1]
        return Item(source="ror", source_id=rid, title=title, url=r["id"], entity_type="organization",
                    snippet=_join(acr, f"ROR {rid}", ", ".join(r.get("types") or []), geo.get("name"),
                                  f"créé en {r['established']}" if r.get("established") else "", f"site {site}" if site else ""),
                    country=geo.get("country_code"))

    async def search_text(self, q: str, limit: int) -> list[Item]:
        r = await self._get("https://api.ror.org/v2/organizations", params={"query": q})
        return [self.to_item(x) for x in r.json().get("items", [])[:min(limit, 10)]]


class Cordis(TextConnector):
    """Projets de recherche financés par l'Union européenne."""
    meta = ConnectorMeta(
        name="cordis", label="CORDIS (projets de recherche UE)", homepage="https://cordis.europa.eu", license="CC BY 4.0",
        reliability="official", purpose="public-funding", entity_types=("contract",), rate_limit_per_sec=1)

    @staticmethod
    def to_item(s: dict) -> Item:
        return Item(
            source="cordis", source_id=str(s["id"]), title=_clean(_join(s.get("acronym"), s.get("title")), 180),
            url=f"https://cordis.europa.eu/project/id/{s['id']}", entity_type="contract",
            snippet=_join(f"Projet UE {s['id']}", f"contribution UE {_amount(s.get('ecMaxContribution'), 'EUR')}" if s.get("ecMaxContribution") else "",
                          f"{s.get('startDate', '')} → {s.get('endDate', '')}", _clean(s.get("teaser") or s.get("objective"), 180)),
            date=s.get("startDate") or None, country="EU")

    async def search_text(self, q: str, limit: int) -> list[Item]:
        q = q.replace("'", " ").replace('"', " ")
        r = await self._get("https://cordis.europa.eu/search", params={
            "q": f"contenttype='project' AND '{q}'", "format": "json", "num": min(limit, 20)})
        d = r.json()
        hits = (d.get("content") or {}).get("hits") or d.get("hits") or []
        return [self.to_item(h["source"]) for h in hits if (h.get("source") or {}).get("id")]


class UsaSpending(TextConnector):
    """Contrats fédéraux des États-Unis, avec montants et attributaires."""
    meta = ConnectorMeta(
        name="usaspending", label="USAspending (contrats fédéraux US)", homepage="https://www.usaspending.gov", license=PUBLIC_US,
        reliability="official", purpose="public-procurement", entity_types=("contract",), rate_limit_per_sec=2)

    @staticmethod
    def to_item(r: dict) -> Item:
        return Item(
            source="usaspending", source_id=str(r["generated_internal_id"]),
            title=_clean(r.get("Description") or f"Contrat {r.get('Award ID')}", 160),
            url=f"https://www.usaspending.gov/award/{r['generated_internal_id']}", entity_type="contract",
            snippet=_join(f"Contrat {r.get('Award ID')}", f"attributaire : {r.get('Recipient Name')}",
                          f"acheteur : {r.get('Awarding Agency')}", _amount(r.get("Award Amount"), "USD")),
            date=r.get("Start Date"), country="US")

    async def _awards(self, filters: dict, limit: int) -> list[Item]:
        from datetime import date
        r = await self._post("https://api.usaspending.gov/api/v2/search/spending_by_award/", json={
            "filters": {**filters, "award_type_codes": ["A", "B", "C", "D"],
                        "time_period": [{"start_date": "2008-01-01", "end_date": date.today().isoformat()}]},
            "fields": ["Award ID", "Recipient Name", "Award Amount", "Awarding Agency", "Start Date", "Description",
                       "generated_internal_id"],
            "limit": min(limit, 50), "page": 1, "sort": "Award Amount", "order": "desc"})
        return [self.to_item(x) for x in r.json().get("results", []) if x.get("generated_internal_id")]

    async def search_text(self, q: str, limit: int) -> list[Item]:
        return await self._awards({"keywords": [q]}, limit) if len(q) >= 3 else []

    async def by_recipient(self, name: str, limit: int = 15) -> list[Item]:
        return await self._awards({"recipient_search_text": [name]}, limit) if len(name) >= 3 else []


class FederalRegister(TextConnector):
    """Journal officiel des États-Unis : règles, avis, sanctions administratives."""
    meta = ConnectorMeta(
        name="fedregister", label="Federal Register (US)", homepage="https://www.federalregister.gov", license=PUBLIC_US,
        reliability="official", purpose="legislation", entity_types=("document",), rate_limit_per_sec=2)

    @staticmethod
    def to_item(r: dict) -> Item:
        return Item(
            source="fedregister", source_id=r["document_number"], title=_clean(r.get("title"), 180), url=r["html_url"],
            entity_type="document", snippet=_join(r.get("type"), ", ".join(a.get("name") or a.get("raw_name", "") for a in (r.get("agencies") or [])[:3]),
                                                   _clean(r.get("abstract"), 220)),
            date=r.get("publication_date"), country="US")

    async def search_text(self, q: str, limit: int) -> list[Item]:
        r = await self._get("https://www.federalregister.gov/api/v1/documents.json",
                            params={"conditions[term]": f'"{q}"', "per_page": min(limit, 8)})
        return [self.to_item(x) for x in r.json().get("results") or []]


class WorldBank(TextConnector):
    """Projets financés par la Banque mondiale."""
    meta = ConnectorMeta(
        name="worldbank", label="Banque mondiale (projets)", homepage="https://projects.worldbank.org", license="CC BY 4.0",
        reliability="official", purpose="public-funding", entity_types=("contract",), rate_limit_per_sec=2)

    @staticmethod
    def to_item(p: dict) -> Item:
        total = str(p.get("totalamt") or "").replace(",", "")
        country = p.get("countryshortname")
        return Item(
            source="worldbank", source_id=p["id"], title=_clean(p.get("project_name"), 180),
            url=f"https://projects.worldbank.org/en/projects-operations/project-detail/{p['id']}", entity_type="contract",
            snippet=_join(f"Projet {p['id']}", country if isinstance(country, str) else "",
                          _amount(total, "USD") if total not in ("", "0") else "",
                          f"emprunteur : {_clean(p['borrower'], 80)}" if p.get("borrower") else "",
                          f"exécution : {_clean(p['impagency'], 80)}" if p.get("impagency") else ""),
            date=(p.get("boardapprovaldate") or "")[:10] or None)

    async def search_text(self, q: str, limit: int) -> list[Item]:
        r = await self._get("https://search.worldbank.org/api/v3/projects", params={"format": "json", "qterm": q, "rows": min(limit, 20)})
        return [self.to_item(p) for p in (r.json().get("projects") or {}).values() if isinstance(p, dict) and p.get("id")]


class ClinicalTrials(TextConnector):
    """Essais cliniques déclarés : promoteur, statut, pathologie (jamais les investigateurs)."""
    meta = ConnectorMeta(
        name="clinicaltrials", label="ClinicalTrials.gov", homepage="https://clinicaltrials.gov", license=PUBLIC_US,
        reliability="official", purpose="research", entity_types=("document",), rate_limit_per_sec=2)

    @staticmethod
    def to_item(s: dict) -> Item | None:
        p = s["protocolSection"]
        idm, st = p["identificationModule"], p.get("statusModule") or {}
        lead = ((p.get("sponsorCollaboratorsModule") or {}).get("leadSponsor")) or {}
        return Item(
            source="clinicaltrials", source_id=idm["nctId"], title=_clean(idm.get("briefTitle"), 180),
            url=f"https://clinicaltrials.gov/study/{idm['nctId']}", entity_type="document",
            snippet=_join(idm["nctId"], f"promoteur : {lead['name']}" if lead.get("name") and lead.get("class") != "INDIV" else "",
                          (st.get("overallStatus") or "").lower().replace("_", " "),
                          ", ".join(((p.get("conditionsModule") or {}).get("conditions") or [])[:3])),
            date=(st.get("startDateStruct") or {}).get("date"))

    async def search_text(self, q: str, limit: int) -> list[Item]:
        r = await self._get("https://clinicaltrials.gov/api/v2/studies", params={
            "query.term": q, "pageSize": min(limit, 20),
            "fields": "IdentificationModule,StatusModule,SponsorCollaboratorsModule,ConditionsModule"})
        return [i for i in map(self.to_item, r.json().get("studies", [])) if i]


class DataGouv(TextConnector):
    """Jeux de données publics français."""
    meta = ConnectorMeta(
        name="datagouv", label="data.gouv.fr (jeux de données)", homepage="https://www.data.gouv.fr", license=LO,
        reliability="official", purpose="open-data", entity_types=("document",), rate_limit_per_sec=3)

    @staticmethod
    def to_item(d: dict) -> Item:
        org = (d.get("organization") or {}).get("name")
        return Item(source="datagouv", source_id=d["id"], title=_clean(d.get("title"), 180), url=d["page"], entity_type="document",
                    snippet=_join("Jeu de données", f"publié par {org}" if org else "", _clean(d.get("description"), 200)),
                    date=(d.get("last_update") or "")[:10] or None, country="FR", reliability="official" if org else "community")

    async def search_text(self, q: str, limit: int) -> list[Item]:
        r = await self._get("https://www.data.gouv.fr/api/1/datasets/", params={"q": q, "page_size": min(limit, 20)})
        return [self.to_item(d) for d in r.json().get("data", []) if d.get("page")]


class Crossref(TextConnector):
    """Publications scientifiques et techniques (titre, revue, éditeur, DOI)."""
    meta = ConnectorMeta(
        name="crossref", label="Crossref (publications)", homepage="https://www.crossref.org", license="Métadonnées ouvertes (CC0)",
        reliability="official", purpose="research", entity_types=("document",), rate_limit_per_sec=1)

    @staticmethod
    def to_item(w: dict) -> Item | None:
        title = next(iter(w.get("title") or []), "")
        if not title:
            return None
        parts = ((w.get("issued") or {}).get("date-parts") or [[None]])[0]
        date = "-".join(f"{int(x):02d}" for x in parts) if parts and parts[0] else None
        return Item(source="crossref", source_id=w["DOI"], title=_clean(title, 180), url=f"https://doi.org/{w['DOI']}",
                    entity_type="document", snippet=_join(f"DOI {w['DOI']}", next(iter(w.get("container-title") or []), ""), w.get("publisher"),
                                                           _clean(w.get("abstract"), 180)), date=date)

    async def search_text(self, q: str, limit: int) -> list[Item]:
        r = await self._get("https://api.crossref.org/works", params={
            "query.bibliographic": q, "rows": min(limit, 15), "select": "DOI,title,container-title,publisher,issued,abstract"})
        return [i for i in map(self.to_item, r.json()["message"].get("items", [])) if i]


class Nvd(TextConnector):
    """Vulnérabilités publiées (CVE) touchant un produit ou un éditeur."""
    meta = ConnectorMeta(
        name="nvd", label="NVD (vulnérabilités CVE)", homepage="https://nvd.nist.gov", license=PUBLIC_US,
        reliability="official", purpose="vulnerability-database", entity_types=("vulnerability",), rate_limit_per_sec=0.5,
        quota="5 requêtes / 30 s, sans clé")
    URL = "https://services.nvd.nist.gov/rest/json/cves/2.0"
    CVE = re.compile(r"CVE-\d{4}-\d{4,7}", re.I)

    @staticmethod
    def severity(c: dict) -> str:
        for k in ("cvssMetricV40", "cvssMetricV31", "cvssMetricV30", "cvssMetricV2"):
            for m in (c.get("metrics") or {}).get(k, []):
                d = m["cvssData"]
                return f"CVSS {d['baseScore']} ({(d.get('baseSeverity') or m.get('baseSeverity') or '').lower()})"
        return ""

    @classmethod
    def to_item(cls, c: dict) -> Item:
        desc = next((d["value"] for d in c.get("descriptions", []) if d.get("lang") == "en"), "")
        return Item(source="nvd", source_id=c["id"], title=f"{c['id']} : {_clean(desc, 110)}", url=f"https://nvd.nist.gov/vuln/detail/{c['id']}",
                    entity_type="vulnerability", snippet=_join(cls.severity(c), _clean(desc, 260)), date=(c.get("published") or "")[:10] or None)

    async def search_text(self, q: str, limit: int) -> list[Item]:
        m = self.CVE.search(q)
        if m:
            r = await self._get(self.URL, params={"cveId": m.group(0).upper()})
            return [self.to_item(v["cve"]) for v in r.json().get("vulnerabilities", [])]
        # l'API trie du plus ancien au plus récent : on lit d'abord le total, puis la dernière page
        first = (await self._get(self.URL, params={"keywordSearch": q, "resultsPerPage": 1})).json()
        total = first.get("totalResults", 0)
        if not total:
            return []
        r = await self._get(self.URL, params={"keywordSearch": q, "resultsPerPage": limit, "startIndex": max(0, total - limit)})
        return [self.to_item(v["cve"]) for v in reversed(r.json().get("vulnerabilities", []))]
