"""Recherche fédérée : connecteurs en parallèle → index local → hybride BM25 + vecteurs (RRF) → rerank."""
from __future__ import annotations

import re

import asyncio
from dataclasses import dataclass, field
from typing import Awaitable, Callable

from ..connectors.base import Connector
from ..models import Item
from ..policy import check_query
from ..store import Store
from .embed import HashEmbedder, cosine

RRF_K = 60
LIVE_TIMEOUT = 18
OnPartial = Callable[[str, list[Item], str | None], Awaitable[None]]


@dataclass
class Filters:
    sources: list[str] | None = None
    entity_types: list[str] | None = None
    country: str | None = None
    date_from: str | None = None
    date_to: str | None = None

    def match(self, it: Item) -> bool:
        if self.sources and it.source not in self.sources:
            return False
        if self.entity_types and it.entity_type not in self.entity_types:
            return False
        if self.country and (it.country or "").upper()[:2] != self.country.upper()[:2]:
            return False
        if self.date_from and (it.date or "") < self.date_from:
            return False
        if self.date_to and (it.date or "9999") > self.date_to:
            return False
        return True


@dataclass
class SearchResult:
    query: str
    items: list[Item] = field(default_factory=list)
    errors: dict[str, str] = field(default_factory=dict)
    refused: dict | None = None
    started_at: str = ""
    previous: list[dict] = field(default_factory=list)  # questions proches déjà posées (mémoire)

    def to_dict(self) -> dict:
        return {"query": self.query, "items": [i.to_dict() for i in self.items], "errors": self.errors,
                "refused": self.refused, "started_at": self.started_at, "previous": self.previous}


def rrf(rankings: list[list[str]]) -> dict[str, float]:
    scores: dict[str, float] = {}
    for ranking in rankings:
        for rank, uid in enumerate(ranking):
            scores[uid] = scores.get(uid, 0.0) + 1.0 / (RRF_K + rank + 1)
    return scores


def dedupe(items: list[Item]) -> list[Item]:
    seen, out = set(), []
    for it in items:
        if it.dedup_key not in seen and it.uid not in seen:
            seen.update((it.dedup_key, it.uid))
            out.append(it)
    return out


GENERIC = {"www", "http", "https", "com", "org", "net", "fr", "eu", "io", "de", "uk", "co", "gov", "int", "info",
           "le", "la", "les", "un", "une", "des", "du", "et", "en", "sur", "the", "of", "and", "inc", "sa", "sas"}
DOMAIN_Q = re.compile(r"^\s*(?:https?://)?(?:www\.)?((?:[a-z0-9-]+\.)+[a-z]{2,24})/?\s*$", re.I)
SEMANTIC_MIN = 0.55  # un résultat trouvé seulement « par le sens » doit être vraiment proche


def key_terms(query: str) -> list[str]:
    """Termes qui identifient vraiment le sujet (sans « com », « www », mots vides…)."""
    words = "".join(c if c.isalnum() else " " for c in query.lower()).split()
    return [w for w in words if len(w) > 1 and w not in GENERIC]


def relevant(query: str, it: Item) -> bool:
    """Un résultat de l'index local doit concerner la requête, pas seulement partager « .com »."""
    hay = f"{it.title} {it.snippet} {it.url}".lower()
    m = DOMAIN_Q.match(query)
    if m:  # requête = un domaine : le résultat doit être ce domaine ou un de ses sous-domaines / le citer
        return m.group(1).lower().removeprefix("www.") in hay
    terms = key_terms(query)
    return not terms or any(t in hay for t in terms)


def lexical_rerank(query: str, items: list[Item]) -> list[Item]:
    """Rerank léger : bonus pour la couverture des termes dans le titre. Un cross-encoder viendra en phase 2."""
    terms = {t for t in query.lower().split() if len(t) > 1}
    if not terms:
        return items
    for it in items:
        title = it.title.lower()
        it.score *= 1.0 + 0.5 * sum(t in title for t in terms) / len(terms)
    return named_person_first(query, sorted(items, key=lambda i: i.score, reverse=True))


def named_person_first(query: str, items: list[Item]) -> list[Item]:
    """La requête est le nom d'un responsable public : sa fiche, puis ses comptes, puis ce qui cite son nom entier.
    Les résultats qui ne partagent qu'un prénom sont écartés."""
    from ..links import norm_name
    want = set(norm_name(query).split())

    def names(it: Item, text: str) -> bool:
        return want <= set(norm_name(text).split())
    if len(want) < 2 or not any(i.entity_type == "person" and names(i, i.title) for i in items):
        return items
    kept = [i for i in items if names(i, f"{i.title} {i.snippet}")]
    return sorted(kept, key=lambda i: {"person": 0, "account": 1}.get(i.entity_type, 2) if names(i, i.title) else 2)


class Engine:
    def __init__(self, store: Store, connectors: dict[str, Connector], embedder=None):
        self.store = store
        self.connectors = connectors
        self.embedder = embedder or HashEmbedder()
        from ..memory import Memory
        self.memory = Memory(store, self.embedder)
        self._reindex_if_model_changed()

    def _reindex_if_model_changed(self) -> None:
        """Des vecteurs de deux modèles différents ne sont pas comparables : on recalcule tout l'index."""
        if self.store.get_setting("embedder", "") == self.embedder.name:
            return
        items = [i for i, _ in self.store.vectors()]
        if items:
            self.store.upsert(items, self.embedder.embed([f"{i.title} {i.snippet}" for i in items]))
        self.store.set_setting("embedder", self.embedder.name)

    async def adopt(self, embedder) -> None:
        """Passe à un autre modèle en cours de route : l'index et les questions mémorisées sont recalculés."""
        texts = {i.uid: f"{i.title} {i.snippet}" for i, _ in self.store.vectors()}
        ready = dict(zip(texts, await asyncio.to_thread(embedder.embed, list(texts.values())))) if texts else {}
        items = [i for i, _ in self.store.vectors()]  # relu : des résultats ont pu arriver pendant le calcul
        late = [i for i in items if i.uid not in ready]
        if late:
            ready |= dict(zip([i.uid for i in late], embedder.embed([f"{i.title} {i.snippet}" for i in late])))
        self.embedder = self.memory.embedder = embedder
        if items:
            self.store.upsert(items, [ready[i.uid] for i in items])
        self.memory.reindex()
        self.store.set_setting("embedder", embedder.name)

    async def _live(self, name: str, conn: Connector, query: str, limit: int,
                    max_wait: float = LIVE_TIMEOUT) -> tuple[str, list[Item] | Exception]:
        try:
            items = await asyncio.wait_for(conn.search_live(query, limit), timeout=min(max_wait, LIVE_TIMEOUT))
            conn.status.update(ok=True, last_error=None)
            return name, items
        except Exception as e:  # noqa: BLE001
            if isinstance(e, TimeoutError) and max_wait < LIVE_TIMEOUT:
                return name, TimeoutError("n'a pas répondu à temps")  # attente écourtée : la source n'est pas en panne
            conn.status.update(ok=False, last_error=str(e) or type(e).__name__)
            return name, e

    async def search(self, query: str, filters: Filters | None = None, live: bool = True,
                     limit: int = 50, on_partial: OnPartial | None = None,
                     max_wait: float = LIVE_TIMEOUT) -> SearchResult:
        """`max_wait` : secondes laissées à chaque source ; les plus lentes sont alors signalées en erreur.
        `on_partial(source, items, error)` est appelé dès qu'une source répond, pour l'affichage progressif."""
        from ..models import now_iso
        filters = filters or Filters()
        res = SearchResult(query=query, started_at=now_iso())
        verdict = check_query(query)
        if not verdict.allowed:
            res.refused = {"reason": verdict.reason, "alternative": verdict.alternative}
            self.store.audit("search", query, [], 0, "refused")
            return res

        fresh_new: set[str] = set()  # résultats entrés dans l'index pendant cette recherche
        active = {n: c for n, c in self.connectors.items() if not filters.sources or n in filters.sources}
        if live and active:
            fresh: list[Item] = []
            tasks = [self._live(n, c, query, 20, max_wait) for n, c in active.items()]
            for fut in asyncio.as_completed(tasks):
                name, out = await fut
                if isinstance(out, Exception):
                    res.errors[name] = str(out) or type(out).__name__
                    if on_partial:
                        await on_partial(name, [], res.errors[name])
                else:
                    fresh.extend(out)
                    if on_partial:
                        await on_partial(name, [i for i in out if filters.match(i)], None)
            if fresh:
                known = self.store.first_seen([i.uid for i in fresh])
                vecs = self.embedder.embed([f"{i.title} {i.snippet}" for i in fresh])
                self.store.upsert(fresh, vecs)
                for i in fresh:
                    i.first_seen = known.get(i.uid, i.collected_at)
                fresh_new = {i.uid for i in fresh if i.uid not in known}
            else:
                fresh_new = set()
        else:
            fresh_new = set()  # index local seul : tout est « déjà vu »

        # hybride sur l'index local (qui contient maintenant les résultats frais)
        bm = [(i, s) for i, s in self.store.bm25(" ".join(key_terms(query)) or query, limit=200)
              if filters.match(i) and relevant(query, i)]
        qv = self.embedder.embed([query])[0]
        vec = sorted(((i, c) for i, v in self.store.vectors() if filters.match(i)
                      and ((c := cosine(qv, v)) >= SEMANTIC_MIN or relevant(query, i))
                      and (not DOMAIN_Q.match(query) or relevant(query, i))),
                     key=lambda x: x[1], reverse=True)[:200]
        by_uid = {i.uid: i for i, _ in bm} | {i.uid: i for i, _ in vec}
        scores = rrf([[i.uid for i, _ in bm], [i.uid for i, _ in vec]])
        items = []
        for uid, s in scores.items():
            it = by_uid[uid]
            it.score = s
            items.append(it)
        items = lexical_rerank(query, sorted(items, key=lambda i: i.score, reverse=True))
        res.items = dedupe(items)[:limit]
        for it in res.items:
            it.seen_before = it.uid not in fresh_new
        if self.memory:
            res.previous = self.memory.similar(query)
            self.memory.record("search", query, [i.uid for i in res.items])
        self.store.audit("search", query, list(active), len(res.items),
                         "partial" if res.errors else "ok")
        return res
