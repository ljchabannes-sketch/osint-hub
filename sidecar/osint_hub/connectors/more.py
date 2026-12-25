"""Connecteurs de la phase 2 : SIRENE, BOAMP, Wayback Machine, SEC EDGAR, Companies House, OpenCorporates.

OCCRP Aleph n'est volontairement pas intégré : la base contient des fuites de données (hors périmètre).
"""
from __future__ import annotations

import ast
import os
import re
from urllib.parse import quote, urlsplit

from ..models import ConnectorMeta, Item
from .base import Connector
from .sources import CrtSh

NATURE = {"5": "société commerciale", "7": "personne morale de droit public", "9": "groupement de droit privé",
          "6": "autre personne morale", "8": "organisme privé", "4": "personne morale de droit public", "2": "groupement"}


def _secret(name: str, env: str) -> str | None:
    from ..secrets import get_secret
    return get_secret(name) or os.environ.get(env)


class Sirene(Connector):
    """Annuaire des entreprises (INSEE SIRENE + RNE), API publique de l'État sans clé."""
    meta = ConnectorMeta(
        name="sirene", label="SIRENE (Annuaire des entreprises)", homepage="https://annuaire-entreprises.data.gouv.fr",
        license="Licence Ouverte 2.0", reliability="official", purpose="company-registry",
        entity_types=("organization",), rate_limit_per_sec=6, quota="7 requêtes/s, sans clé")
    URL = "https://recherche-entreprises.api.gouv.fr/search"

    @staticmethod
    def to_item(r: dict) -> Item | None:
        nj = str(r.get("nature_juridique") or "")
        if nj.startswith("1") or r.get("statut_diffusion") == "P":
            return None  # entrepreneur individuel (une personne) ou diffusion restreinte : exclu
        s = r.get("siege") or {}
        # dirigeants : uniquement nom et fonction (information professionnelle publique), jamais la naissance
        dirs = [f"{(d.get('prenoms') or '').split(' ')[0].title()} {(d.get('nom') or '').title()} ({d.get('qualite') or 'dirigeant'})".strip()
                if d.get("type_dirigeant") == "personne physique" else f"{d.get('denomination') or ''} ({d.get('qualite') or 'dirigeant'})"
                for d in (r.get("dirigeants") or [])[:4] if d.get("nom") or d.get("denomination")]
        etat = "active" if r.get("etat_administratif") == "A" else "cessée"
        return Item(
            source="sirene", source_id=r["siren"], title=r.get("nom_complet") or r["siren"],
            url=f"https://annuaire-entreprises.data.gouv.fr/entreprise/{r['siren']}", entity_type="organization",
            snippet=f"SIREN {r['siren']} · NAF {r.get('activite_principale', '')} · {NATURE.get(nj[:1], 'personne morale')}"
                    f" · {etat} · siège {s.get('libelle_commune') or 'non précisé'} · {r.get('nombre_etablissements_ouverts', '?')} établ. ouverts"
                    + (f" · dirigeants : {', '.join(dirs)}" if dirs else ""),
            date=r.get("date_creation"), country="FR")

    async def search_live(self, query: str, limit: int = 20) -> list[Item]:
        r = await self._get(self.URL, params={"q": query, "per_page": min(limit, 25)})
        return [i for i in (self.to_item(x) for x in r.json().get("results", [])) if i]

    async def led_by(self, name: str, limit: int = 15) -> list[Item]:
        """Sociétés commerciales et organismes publics dont un dirigeant porte ce nom. Écartés : entreprises individuelles,
        indivisions, sociétés civiles (patrimoine familial) et simples associés."""
        from ..links import norm_name
        want = set(norm_name(name).split())
        r = await self._get(self.URL, params={"q": name, "per_page": 25})
        out = []
        for x in r.json().get("results", []):
            roles = [d.get("qualite") or "" for d in x.get("dirigeants") or [] if d.get("type_dirigeant") == "personne physique"
                     and want <= set(norm_name(f"{d.get('prenoms') or ''} {d.get('nom') or ''}").split())]
            roles = [q for q in roles if q and not q.lower().startswith("associé")]
            if len(want) > 1 and roles and str(x.get("nature_juridique") or "")[:1] in ("4", "5", "7", "8") and (it := self.to_item(x)):
                it.snippet = f"{name} : {', '.join(roles)} (homonymie possible) · {it.snippet}"
                out.append(it)
        return out[:limit]

    async def get_item(self, source_id: str) -> Item | None:
        r = await self._get(self.URL, params={"q": source_id, "per_page": 1})
        res = r.json().get("results") or []
        return self.to_item(res[0]) if res else None


def _first(v):
    if isinstance(v, str) and v.startswith("["):
        try:
            v = ast.literal_eval(v)
        except (ValueError, SyntaxError):
            return v
    return v[0] if isinstance(v, list) and v else (None if v in ("None", None) else v)


class Boamp(Connector):
    """Bulletin officiel des annonces des marchés publics (DILA), via l'API opendatasoft."""
    meta = ConnectorMeta(
        name="boamp", label="BOAMP (marchés publics FR)", homepage="https://www.boamp.fr",
        license="Licence Ouverte 2.0", reliability="official", purpose="public-procurement",
        entity_types=("contract",), rate_limit_per_sec=3)
    URL = "https://boamp-datadila.opendatasoft.com/api/explore/v2.1/catalog/datasets/boamp/records"

    @staticmethod
    def to_item(r: dict) -> Item:
        tit = _first(r.get("titulaire"))
        return Item(
            source="boamp", source_id=r["idweb"], title=r.get("objet") or r["idweb"],
            url=r.get("url_avis") or f"https://www.boamp.fr/pages/avis/?q=idweb:{r['idweb']}", entity_type="contract",
            snippet=f"Avis {r['idweb']} · {r.get('nature_libelle', '')} · acheteur : {r.get('nomacheteur', '')}"
                    + (f" · attributaire : {tit}" if tit else "")
                    + (f" · {_first(r.get('type_marche_facette')) or ''}"),
            date=r.get("dateparution"), country="FR")

    async def search_live(self, query: str, limit: int = 20) -> list[Item]:
        q = query.replace('"', " ")
        r = await self._get(self.URL, params={"where": f'search("{q}")', "limit": min(limit, 100),
                                              "order_by": "dateparution desc"})
        return [self.to_item(x) for x in r.json().get("results", [])]

    async def by_party(self, name: str, limit: int = 15) -> list[Item]:
        """Marchés où l'organisation est acheteuse ou attributaire."""
        n = name.replace('"', " ")
        r = await self._get(self.URL, params={"where": f'nomacheteur like "{n}" or titulaire like "{n}"',
                                              "limit": limit, "order_by": "dateparution desc"})
        return [self.to_item(x) for x in r.json().get("results", [])]


class Wayback(Connector):
    """Archives de l'Internet Archive : captures historiques d'un domaine (API CDX)."""
    meta = ConnectorMeta(
        name="wayback", label="Wayback Machine", homepage="https://web.archive.org",
        license="Consultation publique (Internet Archive)", reliability="official", purpose="web-archive",
        entity_types=("archive",), rate_limit_per_sec=1)

    async def search_live(self, query: str, limit: int = 20) -> list[Item]:
        q = query.strip().lower()
        if not CrtSh.looks_like_domain(q):
            return []
        r = await self._get("https://web.archive.org/cdx/search/cdx",
                            params={"url": q, "output": "json", "fl": "timestamp,original,statuscode",
                                    "collapse": "timestamp:4", "filter": "statuscode:200", "limit": 400})
        rows = r.json()[1:] if r.text.strip() else []
        rows = rows[-limit:][::-1]  # une capture par an, la plus récente d'abord
        # titre tiré de l'adresse renvoyée par l'archive, jamais de la requête (peut venir de l'IA)
        return [Item(source="wayback", source_id=f"{q}@{ts}", title=f"{urlsplit(orig).hostname or 'Page'} archivé le {ts[:4]}-{ts[4:6]}-{ts[6:8]}",
                     url=f"https://web.archive.org/web/{ts}/{orig}", entity_type="archive",
                     snippet=f"Capture Internet Archive de {orig}", date=f"{ts[:4]}-{ts[4:6]}-{ts[6:8]}")
                for ts, orig, _ in rows]


class Edgar(Connector):
    """SEC EDGAR : sociétés cotées aux États-Unis. La SEC exige un contact dans l'en-tête User-Agent."""
    meta = ConnectorMeta(
        name="edgar", label="SEC EDGAR (US)", homepage="https://www.sec.gov/edgar", license="Domaine public (US)",
        reliability="official", purpose="company-registry", entity_types=("organization",), rate_limit_per_sec=5,
        requires_key=True, quota="10 requêtes/s ; contact (e-mail) obligatoire, à saisir comme « clé »")

    async def search_live(self, query: str, limit: int = 20) -> list[Item]:
        contact = _secret("edgar", "SEC_CONTACT")
        if not contact:
            raise PermissionError("La SEC exige un e-mail de contact : Sources → EDGAR → Clé… (votre e-mail).")
        r = await self._get("https://efts.sec.gov/LATEST/search-index", params={"keysTyped": query},
                            headers={"User-Agent": f"OSINT-Hub {contact}"})
        out = []
        for h in r.json().get("hits", {}).get("hits", [])[:limit]:
            s = h.get("_source", {})
            cik = str(h.get("_id", "")).lstrip("0")
            name = (s.get("entity") or s.get("display_names", [""])[0] or cik)
            out.append(Item(source="edgar", source_id=cik, title=name, entity_type="organization",
                            url=f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik}",
                            snippet=f"CIK {cik}" + (f" · tickers {', '.join(s['tickers'])}" if s.get("tickers") else ""),
                            country="US"))
        return out


class CompaniesHouse(Connector):
    meta = ConnectorMeta(
        name="companieshouse", label="Companies House (UK)", homepage="https://find-and-update.company-information.service.gov.uk",
        license="Open Government Licence", reliability="official", purpose="company-registry",
        entity_types=("organization",), rate_limit_per_sec=2, requires_key=True, quota="clé gratuite (600 req / 5 min)")

    async def search_live(self, query: str, limit: int = 20) -> list[Item]:
        key = _secret("companieshouse", "COMPANIES_HOUSE_API_KEY")
        if not key:
            raise PermissionError("Clé Companies House absente (gratuite sur developer.company-information.service.gov.uk).")
        r = await self._get("https://api.company-information.service.gov.uk/search/companies",
                            params={"q": query, "items_per_page": limit}, auth=(key, ""))
        return [Item(source="companieshouse", source_id=c["company_number"], title=c.get("title", ""),
                     entity_type="organization", country="GB", date=c.get("date_of_creation"),
                     url=f"https://find-and-update.company-information.service.gov.uk/company/{c['company_number']}",
                     snippet=f"N° {c['company_number']} · {c.get('company_type', '')} · {c.get('company_status', '')}"
                             f" · {(c.get('address') or {}).get('locality', '')}")
                for c in r.json().get("items", [])]


class OpenCorporates(Connector):
    meta = ConnectorMeta(
        name="opencorporates", label="OpenCorporates", homepage="https://opencorporates.com",
        license="ODbL (attribution obligatoire)", reliability="community", purpose="company-registry",
        entity_types=("organization",), rate_limit_per_sec=1, requires_key=True, quota="clé API OpenCorporates")

    async def search_live(self, query: str, limit: int = 20) -> list[Item]:
        key = _secret("opencorporates", "OPENCORPORATES_API_TOKEN")
        if not key:
            raise PermissionError("Clé OpenCorporates absente (opencorporates.com/api_accounts).")
        r = await self._get("https://api.opencorporates.com/v0.4/companies/search",
                            params={"q": query, "per_page": limit, "api_token": key})
        out = []
        for w in r.json().get("results", {}).get("companies", []):
            c = w["company"]
            out.append(Item(source="opencorporates", source_id=f"{c['jurisdiction_code']}/{c['company_number']}",
                            title=c.get("name", ""), entity_type="organization", reliability="community",
                            url=c.get("opencorporates_url", ""), date=c.get("incorporation_date"),
                            country=(c.get("jurisdiction_code") or "")[:2].upper() or None,
                            snippet=f"{c.get('jurisdiction_code', '')} n° {c['company_number']} · {c.get('company_type') or ''}"
                                    f" · {c.get('current_status') or ''} · source OpenCorporates"))
        return out
