"""Connecteurs de la phase 1 : GLEIF, OpenSanctions, TED, crt.sh, GDELT."""
from __future__ import annotations

import os
import re
from urllib.parse import quote

from ..models import ConnectorMeta, Item
from .base import Connector


def _pick_lang(d, prefer=("fra", "eng")) -> str:
    if isinstance(d, str):
        return d
    if not isinstance(d, dict) or not d:
        return ""
    for k in prefer:
        if k in d:
            v = d[k]
            return v[0] if isinstance(v, list) else v
    v = next(iter(d.values()))
    return v[0] if isinstance(v, list) else v


class Gleif(Connector):
    meta = ConnectorMeta(
        name="gleif", label="GLEIF (LEI)", homepage="https://www.gleif.org", license="CC0",
        reliability="official", purpose="company-registry", entity_types=("organization",),
        rate_limit_per_sec=5)

    @staticmethod
    def to_item(rec: dict) -> Item:
        a = rec["attributes"]
        e = a["entity"]
        addr = e.get("legalAddress") or {}
        return Item(
            source="gleif", source_id=a["lei"], title=e["legalName"]["name"],
            url=f"https://search.gleif.org/#/record/{a['lei']}", entity_type="organization",
            snippet=f"LEI {a['lei']} · {(e.get('legalForm') or {}).get('id') or ''} · {addr.get('city', '')} "
                    f"({addr.get('country', '')}) · statut {e.get('status', '')}",
            date=(a.get("registration") or {}).get("lastUpdateDate"), country=addr.get("country"))

    async def search_live(self, query: str, limit: int = 20) -> list[Item]:
        r = await self._get("https://api.gleif.org/api/v1/lei-records",
                            params={"filter[fulltext]": query, "page[size]": limit})
        return [self.to_item(rec) for rec in r.json().get("data", [])]

    async def get_item(self, source_id: str) -> Item | None:
        r = await self._get(f"https://api.gleif.org/api/v1/lei-records/{source_id}")
        return self.to_item(r.json()["data"])

    async def _relation(self, lei: str, rel: str, limit: int) -> list[Item]:
        import httpx
        try:
            r = await self._get(f"https://api.gleif.org/api/v1/lei-records/{lei}/{rel}",
                                params={"page[size]": limit})
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 404:  # pas de relation déclarée
                return []
            raise
        data = r.json().get("data") or []
        return [self.to_item(d) for d in (data if isinstance(data, list) else [data])]

    async def parents(self, lei: str) -> list[Item]:
        direct = await self._relation(lei, "direct-parent", 1)
        ultimate = await self._relation(lei, "ultimate-parent", 1)
        return direct + [u for u in ultimate if all(u.source_id != d.source_id for d in direct)]

    async def children(self, lei: str, limit: int = 25) -> list[Item]:
        return await self._relation(lei, "direct-children", limit)


class OpenSanctions(Connector):
    meta = ConnectorMeta(
        name="opensanctions", label="OpenSanctions", homepage="https://www.opensanctions.org",
        license="CC BY-NC 4.0 (usage non commercial)", reliability="community", purpose="sanctions",
        entity_types=("sanction", "organization"), rate_limit_per_sec=2, requires_key=True,
        quota="clé gratuite pour un usage non commercial")

    def api_key(self) -> str | None:
        from ..secrets import get_secret
        return get_secret("opensanctions") or os.environ.get("OPENSANCTIONS_API_KEY")

    async def search_live(self, query: str, limit: int = 20) -> list[Item]:
        key = self.api_key()
        if not key:
            raise PermissionError("Clé OpenSanctions absente (Sources → OpenSanctions → ajouter une clé).")
        r = await self._get("https://api.opensanctions.org/search/default",
                            params={"q": query, "limit": limit, "schema": "Organization"},
                            headers={"Authorization": f"ApiKey {key}"})
        out = []
        for res in r.json().get("results", []):
            props = res.get("properties", {})
            out.append(Item(
                source="opensanctions", source_id=res["id"], title=res.get("caption", res["id"]),
                url=f"https://www.opensanctions.org/entities/{res['id']}/", entity_type="sanction",
                snippet=f"{res.get('schema')} · listes : {', '.join(res.get('datasets', [])[:5])}",
                date=res.get("last_change"), country=(props.get("country") or [None])[0],
                reliability="community"))
        return out


class Ted(Connector):
    meta = ConnectorMeta(
        name="ted", label="TED (marchés publics UE)", homepage="https://ted.europa.eu",
        license="Réutilisation libre (décision 2011/833/UE)", reliability="official",
        purpose="public-procurement", entity_types=("contract",), rate_limit_per_sec=2)

    FIELDS = ["publication-number", "notice-title", "publication-date", "buyer-country", "buyer-name"]

    async def search_live(self, query: str, limit: int = 20) -> list[Item]:
        q = query.replace('"', " ")
        r = await self._post("https://api.ted.europa.eu/v3/notices/search",
                             json={"query": f'FT~"{q}"', "fields": self.FIELDS, "limit": limit,
                                   "sort": [{"field": "publication-date", "order": "desc"}]})
        out = []
        for n in r.json().get("notices", []):
            num = n["publication-number"]
            buyer = _pick_lang(n.get("buyer-name"))
            country = (n.get("buyer-country") or [None])[0]
            out.append(Item(
                source="ted", source_id=num, title=_pick_lang(n.get("notice-title")) or num,
                url=f"https://ted.europa.eu/fr/notice/-/detail/{num}", entity_type="contract",
                snippet=f"Avis {num} · acheteur : {buyer}", date=(n.get("publication-date") or "")[:10],
                country=country))
        return out


# nom d'hôte seul (ou IPv4) : ni schéma, ni chemin, ni paramètres
HOSTNAME = re.compile(r"(?=.{4,253}$)(?:(?!-)[^\W_](?:[\w-]{0,61}[^\W_])?\.)+(?:[^\W\d_]{2,63}|xn--[a-z0-9-]{2,59})"
                      r"|(?:\d{1,3}\.){3}\d{1,3}", re.I)


class CrtSh(Connector):
    meta = ConnectorMeta(
        name="crtsh", label="crt.sh (Certificate Transparency)", homepage="https://crt.sh",
        license="Données publiques CT", reliability="community", purpose="certificate-transparency",
        entity_types=("domain",), rate_limit_per_sec=0.5)

    @staticmethod
    def looks_like_domain(q: str) -> bool:
        return bool(HOSTNAME.fullmatch(q.strip().lstrip("*.%")))

    async def search_live(self, query: str, limit: int = 20) -> list[Item]:
        if not self.looks_like_domain(query):
            return []  # crt.sh ne sert qu'aux noms de domaine
        domain = query.strip().lstrip("*.%")
        r = await self._get(f"https://crt.sh/?q={quote('%.' + domain)}&output=json")
        seen, out = set(), []
        for c in sorted(r.json(), key=lambda c: c.get("entry_timestamp", ""), reverse=True):
            for name in c.get("name_value", "").split("\n"):
                name = name.strip().lower()
                if not name or name in seen:
                    continue
                seen.add(name)
                out.append(Item(
                    source="crtsh", source_id=f"{c['id']}:{name}", title=name,
                    url=f"https://crt.sh/?id={c['id']}", entity_type="domain",
                    snippet=f"Émetteur : {c.get('issuer_name', '')} · valide {c.get('not_before', '')[:10]} → "
                            f"{c.get('not_after', '')[:10]}", date=(c.get("entry_timestamp") or "")[:10],
                    reliability="community"))
                if len(out) >= limit:
                    return out
        return out


class Gdelt(Connector):
    meta = ConnectorMeta(
        name="gdelt", label="GDELT (actualités)", homepage="https://www.gdeltproject.org",
        license="Usage libre avec citation", reliability="community", purpose="news",
        entity_types=("event",), rate_limit_per_sec=0.2, quota="1 requête / 5 s")

    async def search_live(self, query: str, limit: int = 20) -> list[Item]:
        r = await self._get("https://api.gdeltproject.org/api/v2/doc/doc",
                            params={"query": query, "mode": "artlist", "format": "json",
                                    "maxrecords": limit, "sort": "datedesc"})
        try:
            data = r.json()
        except ValueError:  # GDELT renvoie du texte brut quand on dépasse le débit
            raise RuntimeError(f"GDELT : {r.text[:120]}") from None
        out = []
        for a in data.get("articles", []):
            d = a.get("seendate", "")
            out.append(Item(
                source="gdelt", source_id=a["url"], title=a.get("title", a["url"]), url=a["url"],
                entity_type="event", snippet=f"{a.get('domain', '')} · {a.get('language', '')}",
                date=f"{d[:4]}-{d[4:6]}-{d[6:8]}" if len(d) >= 8 else None,
                country=a.get("sourcecountry"), reliability="unverified"))
        return out
