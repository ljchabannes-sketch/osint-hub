"""Lecture de pages web publiques pour trouver des liens entre entités.

Règles : robots.txt respecté, aucune authentification ni contournement, lecture seule, une page par
domaine toutes les 2 s, taille plafonnée. Le texte des pages sert d'indice ; la page est citée comme preuve.
"""
from __future__ import annotations

import asyncio
import codecs
import html
import ipaddress
import re
import socket
import ssl
import time
import zlib
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import httpcore
import httpx

from .connectors.base import USER_AGENT

MAX_BYTES = 600_000
MAX_REDIRECTS = 4
# Jeux de caractères du web acceptés ; tout autre (punycode, unicode_escape…) est lu en UTF-8.
WEB_CHARSETS = {"utf-8", "utf-16", "utf-16-le", "utf-16-be", "ascii", "latin-1", "shift_jis", "euc_jp", "euc_kr",
                "gb2312", "gbk", "gb18030", "big5", "koi8-r", "koi8-u", "iso2022_jp"}


def _charset(name: str | None) -> str:
    try:
        c = codecs.lookup(name or "utf-8").name
    except LookupError:
        return "utf-8"
    return c if c in WEB_CHARSETS or c.startswith(("iso8859-", "cp125")) else "utf-8"


def _join(base: str, href: str) -> str | None:
    try:
        u = urljoin(base, href)
        urlparse(u).netloc  # noqa: B018  lève ValueError sur un hôte mal formé
        return u
    except ValueError:
        return None


def _netloc(u: str) -> str:
    try:
        return urlparse(u).netloc
    except ValueError:
        return ""
FETCH_TIMEOUT = 20  # secondes, pour une page entière (redirections comprises)


async def _public_host(url: str) -> bool:
    """Refuse tout ce qui n'est pas une adresse publique joignable en 80/443 (localhost, réseau privé…)."""
    try:
        u = urlparse(url)
        if u.scheme not in ("http", "https") or not u.hostname or u.username or u.password:
            return False
        if u.port not in (None, 80, 443):
            return False
        infos = await asyncio.get_running_loop().getaddrinfo(u.hostname, u.port or (443 if u.scheme == "https" else 80),
                                                             type=socket.SOCK_STREAM)
    except (OSError, ValueError):  # adresse mal formée, port invalide, nom non encodable
        return False
    addrs = {ipaddress.ip_address(i[4][0].split("%")[0]) for i in infos}
    return bool(addrs) and all(a.is_global and not a.is_multicast for a in addrs)
DOMAIN_RE = re.compile(r"\b((?:[a-z0-9-]+\.)+(?:com|org|net|fr|eu|de|uk|io|gov|int|be|es|it|nl|ch))\b", re.I)


class _PublicOnlyBackend(httpcore.AsyncNetworkBackend):
    """Résout, vérifie et se connecte à l'adresse vérifiée elle-même : une seconde résolution DNS
    (rebinding) ne peut pas renvoyer vers une adresse privée. SNI et certificat restent ceux du nom d'hôte."""

    def __init__(self) -> None:
        self._inner = httpcore.AnyIOBackend()

    async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        try:
            infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError as e:
            raise httpcore.ConnectError(str(e)) from e
        addrs = [ipaddress.ip_address(i[4][0].split("%")[0]) for i in infos]
        if not addrs or not all(a.is_global and not a.is_multicast for a in addrs):
            raise httpcore.ConnectError("adresse non publique refusée")
        return await self._inner.connect_tcp(str(addrs[0]), port, timeout=timeout,
                                             local_address=local_address, socket_options=socket_options)

    async def connect_unix_socket(self, *args, **kwargs):
        raise httpcore.ConnectError("sockets unix désactivées")

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)


def _public_client() -> httpx.AsyncClient:
    transport = httpx.AsyncHTTPTransport()
    transport._pool = httpcore.AsyncConnectionPool(ssl_context=ssl.create_default_context(),  # noqa: SLF001
                                                   network_backend=_PublicOnlyBackend())
    return httpx.AsyncClient(transport=transport, timeout=10, follow_redirects=False, trust_env=False,
                             headers={"User-Agent": USER_AGENT})


class WebReader:
    def __init__(self, client: httpx.AsyncClient | None = None):
        self.client = client or _public_client()
        self.robots: dict[str, RobotFileParser | None] = {}
        self.last: dict[str, float] = {}

    async def _get(self, url: str, limit: int) -> tuple[httpx.Response, str] | None:
        """GET vers une adresse publique uniquement, redirections suivies à la main (chaque saut revérifié),
        corps lu en flux et coupé à `limit` octets."""
        for _ in range(MAX_REDIRECTS + 1):
            if not await _public_host(url):
                return None
            async with self.client.stream("GET", url, headers={"Accept-Encoding": "gzip, deflate, identity"}) as r:
                if r.is_redirect and "location" in r.headers:
                    url = urljoin(str(r.url), r.headers["location"])
                    continue
                # Octets bruts, décompressés ici avec un plafond : une « bombe » gzip ne peut pas dépasser `limit`.
                enc = r.headers.get("content-encoding", "identity").strip().lower()
                if enc not in ("identity", "gzip", "deflate"):
                    return None  # br, zstd ou encodages multiples : refusés
                dec = zlib.decompressobj(16 + zlib.MAX_WBITS if enc == "gzip" else zlib.MAX_WBITS) if enc != "identity" else None
                buf, received = bytearray(), 0
                async for raw in r.aiter_raw():
                    received += len(raw)
                    try:
                        buf += dec.decompress(raw, limit - len(buf)) if dec else raw
                    except zlib.error:
                        return None
                    if len(buf) >= limit or received > limit or (dec is not None and dec.eof):
                        break
                return r, bytes(buf[:limit]).decode(_charset(r.charset_encoding), errors="replace")
        return None

    async def _allowed(self, url: str) -> bool:
        host = urlparse(url).netloc
        if host not in self.robots:
            rp = RobotFileParser()
            try:
                got = await asyncio.wait_for(self._get(f"{urlparse(url).scheme}://{host}/robots.txt", 200_000), FETCH_TIMEOUT)
                if got is None or got[0].status_code in (401, 403):
                    self.robots[host] = None  # adresse non publique ou accès refusé : on s'abstient
                else:
                    rp.parse(got[1].splitlines() if got[0].status_code < 400 else [])
                    self.robots[host] = rp
            except (httpx.HTTPError, httpx.InvalidURL, asyncio.TimeoutError, ValueError):
                self.robots[host] = None
        rp = self.robots[host]
        return bool(rp) and rp.can_fetch(USER_AGENT, url)

    async def fetch(self, url: str) -> dict | None:
        """Renvoie {url, title, text, links, domains} ou None si interdit / inaccessible."""
        try:
            if not url.startswith(("http://", "https://")) or not await self._allowed(url):
                return None
        except (httpx.InvalidURL, ValueError):
            return None
        host = urlparse(url).netloc
        wait = 2 - (time.monotonic() - self.last.get(host, 0))
        if wait > 0:
            await asyncio.sleep(wait)
        self.last[host] = time.monotonic()
        try:
            got = await asyncio.wait_for(self._get(url, MAX_BYTES), FETCH_TIMEOUT)
        except (httpx.HTTPError, httpx.InvalidURL, asyncio.TimeoutError, ValueError):
            return None
        if got is None:
            return None
        r, raw = got
        if r.status_code >= 400 or "html" not in r.headers.get("content-type", "html"):
            return None
        links = [u for h in re.findall(r'href=["\']([^"\'#]+)', raw, re.I) if len(h) <= 2048 and (u := _join(str(r.url), h))]
        title = html.unescape((re.search(r"<title[^>]*>(.*?)</title>", raw, re.I | re.S) or [None, ""])[1]).strip()
        body = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", raw)
        text = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", body)).split())
        domains = {n.lower().removeprefix("www.") for u in links if (n := _netloc(u))}
        domains |= {d.lower().removeprefix("www.") for d in DOMAIN_RE.findall(text)}
        domains.discard(host.lower().removeprefix("www."))
        return {"url": str(r.url), "title": title, "text": text[:50_000], "links": links[:500], "domains": sorted(domains)}


def page_url(node: dict) -> str | None:
    if node.get("type") == "domain":
        return f"https://{node['label'].strip().lower()}/"
    u = node.get("url") or ""
    return u if u.startswith("http") and "search.gleif.org" not in u else None
