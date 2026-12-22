"""Lecture de pages web publiques pour trouver des liens entre entités.

Règles : robots.txt respecté, aucune authentification ni contournement, lecture seule, une page par
domaine toutes les 2 s, taille plafonnée. Le texte des pages sert d'indice ; la page est citée comme preuve.
"""
from __future__ import annotations

import asyncio
import html
import re
import time
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import httpx

from .connectors.base import USER_AGENT

MAX_BYTES = 600_000
DOMAIN_RE = re.compile(r"\b((?:[a-z0-9-]+\.)+(?:com|org|net|fr|eu|de|uk|io|gov|int|be|es|it|nl|ch))\b", re.I)


class WebReader:
    def __init__(self, client: httpx.AsyncClient | None = None):
        self.client = client or httpx.AsyncClient(timeout=10, follow_redirects=True, headers={"User-Agent": USER_AGENT})
        self.robots: dict[str, RobotFileParser | None] = {}
        self.last: dict[str, float] = {}

    async def _allowed(self, url: str) -> bool:
        host = urlparse(url).netloc
        if host not in self.robots:
            rp = RobotFileParser()
            try:
                r = await self.client.get(f"{urlparse(url).scheme}://{host}/robots.txt")
                if r.status_code in (401, 403):
                    self.robots[host] = None  # accès refusé : on s'abstient
                else:
                    rp.parse(r.text.splitlines() if r.status_code < 400 else [])
                    self.robots[host] = rp
            except httpx.HTTPError:
                self.robots[host] = None
        rp = self.robots[host]
        return bool(rp) and rp.can_fetch(USER_AGENT, url)

    async def fetch(self, url: str) -> dict | None:
        """Renvoie {url, title, text, links, domains} ou None si interdit / inaccessible."""
        if not url.startswith(("http://", "https://")) or not await self._allowed(url):
            return None
        host = urlparse(url).netloc
        wait = 2 - (time.monotonic() - self.last.get(host, 0))
        if wait > 0:
            await asyncio.sleep(wait)
        self.last[host] = time.monotonic()
        try:
            r = await self.client.get(url)
        except httpx.HTTPError:
            return None
        if r.status_code >= 400 or "html" not in r.headers.get("content-type", "html"):
            return None
        raw = r.text[:MAX_BYTES]
        links = [urljoin(str(r.url), h) for h in re.findall(r'href=["\']([^"\'#]+)', raw, re.I)]
        title = html.unescape((re.search(r"<title[^>]*>(.*?)</title>", raw, re.I | re.S) or [None, ""])[1]).strip()
        body = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", raw)
        text = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", body)).split())
        domains = {urlparse(u).netloc.lower().removeprefix("www.") for u in links if urlparse(u).netloc}
        domains |= {d.lower().removeprefix("www.") for d in DOMAIN_RE.findall(text)}
        domains.discard(host.lower().removeprefix("www."))
        return {"url": str(r.url), "title": title, "text": text[:50_000], "links": links[:500], "domains": sorted(domains)}


def page_url(node: dict) -> str | None:
    if node.get("type") == "domain":
        return f"https://{node['label'].strip().lower()}/"
    u = node.get("url") or ""
    return u if u.startswith("http") and "search.gleif.org" not in u else None
