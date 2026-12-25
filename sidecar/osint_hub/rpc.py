"""Serveur JSON-RPC 2.0 sur stdio (une requête JSON par ligne), lancé par le cœur Tauri."""
from __future__ import annotations

import asyncio
import json
import sys
from typing import Awaitable, Callable

from . import pivots as pivots_mod
from .cases import TRASH_DAYS, Cases, node_from_item
from .connectors import registry
from .search import Engine, Filters
from .store import Store


Notify = Callable[[str, dict], Awaitable[None]]


async def _no_notify(method: str, params: dict) -> None:
    return None


class Api:
    def __init__(self, store: Store | None = None, connectors=None, notify: Notify = _no_notify, embedder=None):
        self.store = store or Store()
        self.engine = Engine(self.store, connectors or registry(), embedder)
        self.notify = notify
        self.jobs: dict[str, asyncio.Task] = {}  # travaux longs que l'utilisateur peut arrêter
        self.cases = Cases(self.store)
        from .watch import Watches
        self.watches = Watches(self.store)
        from .subjects import Subjects
        self.subjects = Subjects(self.store)

    async def _job(self, stream_id: str | None, coro):
        """Exécute un travail long ; arrêté par `cancel`, il renvoie {"cancelled": True} au lieu d'une erreur."""
        if not stream_id:
            return await coro
        task = self.jobs[stream_id] = asyncio.ensure_future(coro)
        try:
            await asyncio.wait({task})
            return {"cancelled": True, "refused": None} if task.cancelled() else task.result()
        finally:
            task.cancel()
            self.jobs.pop(stream_id, None)

    async def cancel(self, stream_id: str):
        task = self.jobs.get(stream_id)
        return bool(task and task.cancel())

    async def search(self, query: str, filters: dict | None = None, live: bool = True,
                     stream_id: str | None = None):
        """Avec `stream_id`, envoie une notification `search.partial` par source dès qu'elle répond."""
        on_partial = None
        if stream_id:
            async def on_partial(source, items, error):
                await self.notify("search.partial", {"stream_id": stream_id, "source": source,
                                                     "items": [i.to_dict() for i in items], "error": error})
        r = await self.engine.search(query, Filters(**(filters or {})), live=live, on_partial=on_partial)
        return r.to_dict()

    # --- dossiers et carte d'enquête ---
    async def case_list(self, trash: bool = False):
        return self.cases.list(trash)

    async def case_trash(self, ids: list):
        self.cases.trash(ids)
        return True

    async def case_restore(self, ids: list):
        self.cases.restore(ids)
        return True

    async def case_empty_trash(self):
        return self.cases.empty_trash()

    async def case_rename(self, id: str, name: str):
        self.cases.rename(id, name)
        return True

    async def case_pin(self, id: str, on: bool = True):
        self.cases.pin(id, on)
        return True

    async def case_duplicate(self, id: str):
        return self.cases.duplicate(id)

    async def case_merge(self, id: str, nodes: list, edges: list):
        return self.cases.merge(id, nodes, edges)

    async def case_create(self, name: str):
        return self.cases.create(name)

    async def case_get(self, id: str):
        return self.cases.get(id)

    async def case_save(self, id: str, nodes: list, edges: list, name: str | None = None):
        return self.cases.save(id, nodes, edges, name)

    async def case_delete(self, id: str):
        self.cases.delete(id)
        return True

    async def case_export_markdown(self, id: str):
        return self.cases.to_markdown(id)

    async def case_export(self, id: str, fmt: str):
        """Écrit le dossier dans Téléchargements (html, md ou json) et renvoie le chemin."""
        from . import export
        c = self.cases.get(id)
        make = {"html": lambda: export.to_html(c), "md": lambda: self.cases.to_markdown(id), "json": lambda: export.to_json(c)}
        if fmt not in make:
            raise ValueError(f"format inconnu : {fmt}")
        return export.save_text(f"{c['name']}.{fmt}", make[fmt]())

    async def case_import(self, text: str):
        from . import export
        d = export.parse_import(text)
        c = self.cases.create(d["name"])
        return self.cases.save(c["id"], d["nodes"], d["edges"], summary=d["summary"])

    async def save_csv(self, name: str, rows: list):
        """Tableau CSV. Ce qui ressemble à une formule est neutralisé (elle s'exécuterait dans un tableur), au début d'une
        cellule comme après une virgule : certains tableurs découpent sur un autre séparateur que le nôtre."""
        import csv
        import io
        import re
        from . import export

        def safe(v: str) -> str:
            v = re.sub(r"""[\s"']{8,}""", " ", v)  # un long remplissage ne doit pas éloigner la formule du séparateur
            return re.sub(r"""(^|[,;\t\r\n])(?=[\s"']{0,8}[=+\-@])""", r"\1'", v)
        buf = io.StringIO()
        w = csv.writer(buf, delimiter=";", quoting=csv.QUOTE_ALL)
        for row in rows[:10000]:
            cells = ["" if v is None else str(v) for v in row]
            w.writerow([safe(v) for v in cells])
        return export.save_text(f"{name}.csv", "\ufeff" + buf.getvalue())

    async def case_add_items(self, id: str, items: list):
        for item in items[:100]:
            await self.case_add_item(id, item)
        return self.cases.get(id)

    async def case_add_item(self, id: str, item: dict):
        """Ajoute un résultat de recherche comme nœud (sans doublon)."""
        from .models import Item
        fields = {k: item[k] for k in Item.__dataclass_fields__ if k in item}
        node = node_from_item(Item(**fields))
        c = self.cases.get(id)
        if all(n["id"] != node["id"] for n in c["nodes"]):
            node["x"], node["y"] = 80 * (len(c["nodes"]) % 6), 120 * (len(c["nodes"]) // 6)
            c["nodes"].append(node)
        return self.cases.save(id, c["nodes"], c["edges"])

    async def pivots(self, node: dict):
        return pivots_mod.available(node)

    async def pivot(self, node: dict, pivot_id: str):
        return await pivots_mod.run_pivot(self.store, self.engine.connectors, node, pivot_id, self.engine.embedder)

    async def explore(self, question: str, depth: int = 2, max_nodes: int = 60, use_ai: bool = True,
                      stream_id: str | None = None):
        from .explore import explore

        async def progress(p):
            if stream_id:
                await self.notify("explore.progress", {"stream_id": stream_id, **p})
        return await self._job(stream_id, explore(self.engine, self.cases, question, depth=depth, max_nodes=max_nodes,
                                                  use_ai=use_ai, progress=progress))

    # --- catalogue d'outils externes ---
    async def catalog(self):
        import pathlib
        import yaml
        from .policy import check_query
        import sys
        base = pathlib.Path(getattr(sys, "_MEIPASS", pathlib.Path(__file__).resolve().parents[2]))  # exécutable autonome ou dépôt
        f = base / "catalog" / "tools.yaml"
        tools = yaml.safe_load(f.read_text(encoding="utf-8")) if f.exists() else []
        return [t for t in tools if check_query(t["name"]).allowed]

    # --- outils intégrés ---
    async def tool_sun(self, lat: float, lon: float, when: str, height_m: float = 10.0):
        from . import tools
        return {"now": tools.sun(lat, lon, when, height_m), "day": tools.sun_day(lat, lon, when[:10])}

    async def tool_exif(self, image_b64: str):
        from . import tools
        self.store.audit("tool", "exif", [], 0, "ok")
        return tools.exif(image_b64)

    async def tool_rdap(self, domain: str):
        from . import tools
        out = await tools.rdap(domain)
        self.store.audit("tool", f"rdap {domain}", ["rdap.org"], 1, "ok")
        return out

    async def tool_infra(self, place: str, kinds: list | None = None, radius_km: float = 5):
        from . import tools
        out = await tools.infra(place, kinds, radius_km)
        self.store.audit("tool", f"infra {place}", ["nominatim", "overpass"], len(out["items"]), "ok")
        return out

    async def tool_crowd(self, area_m2: float | None = None, length_m: float | None = None, width_m: float | None = None):
        from . import tools
        return tools.crowd(area_m2, length_m, width_m)

    async def tool_dorks(self, name: str = "", domain: str = ""):
        from . import tools
        return tools.dorks(name, domain)

    # --- situation en temps réel ---
    async def live(self, tool: str, **params):
        from . import live
        fn = live.TOOLS.get(tool)
        if not fn:
            raise ValueError(f"outil inconnu : {tool}")
        out = await fn(**params)
        self.store.audit("tool", f"{tool} {params}"[:200], [out.get("source", tool)], len(out.get("items", out.get("hosts", []))), "ok")
        return out

    # --- chat ---
    async def chat(self, messages: list, case_id: str | None = None, stream_id: str | None = None, deep: bool = False):
        from .chat import chat
        return await self._job(stream_id, chat(self, messages, case_id, stream_id, deep))

    async def chat_warm(self) -> bool:
        """Modèle local seulement : les fournisseurs en ligne n'ont rien à charger, et rien ne leur est envoyé."""
        from . import ai
        from .chat import SYSTEM
        p = await ai.get_provider(self.store)
        if not isinstance(p, ai.OllamaProvider):
            return False
        try:
            await p.warm(SYSTEM)
        except Exception:  # noqa: BLE001  simple avance : la question chargera le modèle
            return False
        return True

    # --- liens entre sources ---
    async def find_links(self, case_id: str, deep: bool = True):
        from .links import discover_for_case
        return await discover_for_case(self.cases, self.store, self.engine.embedder, case_id, deep)

    # --- surveillance ---
    async def _explore_quiet(self, question: str, depth: int = 2, max_nodes: int = 60):
        from .explore import explore
        return await explore(self.engine, self.cases, question, depth=depth, max_nodes=max_nodes)

    async def watch_add(self, question: str, interval_hours: int = 168, case_id: str | None = None,
                        depth: int = 2, max_nodes: int = 60):
        from .policy import check_query
        v = check_query(question)
        if not v.allowed:
            raise ValueError(f"{v.reason} {v.alternative}")
        return self.watches.add(question, interval_hours, case_id, depth, max_nodes)

    # --- suivi par sujet (même sujet, autres formulations ; revérification et changements) ---
    async def subject_track(self, question: str, context: str = "", result_uids: list[str] | None = None,
                            live: bool = False):
        from .policy import check_query
        v = check_query(question)
        if not v.allowed:
            raise ValueError(f"{v.reason} {v.alternative}")
        out = await self.subjects.track(question, context, result_uids, live=live)
        self.store.audit("subject", question, ["dns.google", "internetdb.shodan.io"] if out["kind"] == "domain" and live else [],
                         len(out["changes"]), "ok")
        return out

    async def subject_list(self, limit: int = 50):
        return self.subjects.list(limit)

    async def subject_forget(self, key: str):
        self.subjects.forget(key)

    async def watch_list(self):
        return self.watches.list()

    async def watch_update(self, id: int, enabled: bool | None = None, interval_hours: int | None = None):
        return self.watches.update(id, enabled, interval_hours)

    async def watch_remove(self, id: int):
        self.watches.remove(id)
        return True

    async def watch_run_now(self, id: int):
        alert = await self.watches.run(id, self._explore_quiet)
        return {"watch": self.watches.get(id), "alert": alert}

    async def alerts(self, unread_only: bool = False):
        return {"alerts": self.watches.alerts(unread_only), "unread": self.watches.unread()}

    async def alerts_read(self, id: int | None = None):
        self.watches.mark_read(id)
        return self.watches.unread()

    async def alerts_remove(self, id: int | None = None):
        self.watches.remove_alerts(id)
        return True

    async def ai_status(self):
        from . import ai
        p = await ai.get_provider(self.store)
        return {"provider": p.name if p else None, "ollama_models": await ai.OllamaProvider.models(),
                "settings": ai.settings(self.store), "keys": ai.keys_present()}

    async def ai_set(self, provider: str | None = None, openrouter_model: str | None = None,
                     ollama_model: str | None = None):
        from . import ai
        if provider is not None:
            if provider not in ai.PROVIDERS:
                raise ValueError(f"fournisseur inconnu : {provider}")
            self.store.set_setting("ai_provider", provider)
        if openrouter_model is not None:
            self.store.set_setting("openrouter_model", openrouter_model.strip())
        if ollama_model is not None:
            self.store.set_setting("ollama_model", ollama_model)
        return await self.ai_status()

    async def ai_test(self, provider: str | None = None):
        """Petit appel réel pour vérifier la clé et le modèle (consomme quelques jetons)."""
        from . import ai
        p = await ai.get_provider(self.store, provider)
        if not p:
            return {"ok": False, "provider": None, "message": "Aucun fournisseur disponible (clé absente ou Ollama arrêté)."}
        try:
            out = await p.complete("Réponds en un mot.", "Réponds simplement : OK")
            return {"ok": True, "provider": p.name, "message": out.strip()[:80]}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "provider": p.name, "message": str(e)[:300]}

    async def openrouter_models(self):
        from . import ai
        return await ai.OpenRouterProvider.models()

    async def openrouter_key_info(self):
        from . import ai
        from .secrets import get_secret
        import os
        key = get_secret("openrouter") or os.environ.get("OPENROUTER_API_KEY")
        if not key:
            return None
        return await ai.OpenRouterProvider.key_info(key)

    # --- mémoire ---
    async def memory_similar(self, question: str, kind: str | None = None):
        return self.engine.memory.similar(question, kind)

    async def memory_recent(self, limit: int = 20):
        return self.engine.memory.recent(limit)

    async def memory_forget(self, id: int):
        r = self.store.db.execute("SELECT question FROM memory WHERE id=?", (id,)).fetchone()
        self.engine.memory.forget(id)
        if r:
            self.subjects.forget_question(r["question"])  # la question oubliée sort aussi du suivi par sujet
        return True

    async def sources(self):
        return [{"name": c.meta.name, "label": c.meta.label, "homepage": c.meta.homepage,
                 "license": c.meta.license, "reliability": c.meta.reliability, "quota": c.meta.quota,
                 "requires_key": c.meta.requires_key, "status": c.status}
                for c in self.engine.connectors.values()]

    async def check_source(self, name: str):
        return await self.engine.connectors[name].connect()

    async def audit_log(self, limit: int = 200):
        return self.store.audit_log(limit)

    async def export_audit(self, path: str):
        return self.store.export_audit(path)

    async def clear_audit(self):
        self.store.clear_audit()
        return True

    async def set_retention(self, days: int):
        self.store.set_setting("retention_days", str(int(days)))
        return self.store.apply_retention()

    async def wipe(self):
        self.store.wipe()
        return True

    async def stats(self):
        return {"items": self.store.count(), "retention_days": int(self.store.get_setting("retention_days", "90"))}


async def handle(api: Api, line: str) -> dict:
    try:
        req = json.loads(line)
    except json.JSONDecodeError:
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
    rid, method = req.get("id"), req.get("method", "")
    fn = getattr(api, method, None)
    if method.startswith("_") or not callable(fn):
        return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": f"unknown method {method}"}}
    try:
        return {"jsonrpc": "2.0", "id": rid, "result": await fn(**(req.get("params") or {}))}
    except Exception as e:  # noqa: BLE001
        return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32000, "message": str(e)}}


async def load_model(api: Api) -> None:
    """Premier lancement : tout marche déjà par mots-clés pendant que le modèle de recherche se télécharge (~220 Mo)."""
    import threading
    from .search.embed import default_embedder
    loop, done = asyncio.get_running_loop(), asyncio.Event()
    got = []

    def fetch() -> None:
        got.append(default_embedder())
        try:
            loop.call_soon_threadsafe(done.set)
        except RuntimeError:  # l'application s'est fermée entre-temps
            pass
    threading.Thread(target=fetch, daemon=True).start()  # ne retient pas la fermeture de l'application
    await done.wait()
    if got[0].name != api.engine.embedder.name:
        await api.engine.adopt(got[0])


async def serve() -> None:
    """Requêtes traitées en parallèle : une recherche lente ne bloque pas la page Sources ou le journal."""
    write_lock = asyncio.Lock()

    async def send(msg: dict) -> None:
        async with write_lock:
            sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
            sys.stdout.flush()

    async def notify(method: str, params: dict) -> None:
        await send({"jsonrpc": "2.0", "method": method, "params": params})

    from .search.embed import local_embedder
    model = local_embedder()
    api = Api(notify=notify, embedder=model)
    api.store.apply_retention()
    api.cases.empty_trash(TRASH_DAYS)
    loop = asyncio.get_running_loop()
    tasks: set[asyncio.Task] = set()

    async def on_alert(alert: dict) -> None:
        await notify("watch.alert", alert)
    # la surveillance tourne tant que l'application est ouverte
    scheduler = asyncio.create_task(api.watches.scheduler(api._explore_quiet, on_alert))
    background = [scheduler] if model else [scheduler, asyncio.create_task(load_model(api))]

    async def one(line: str) -> None:
        await send(await handle(api, line))

    while True:
        line = await loop.run_in_executor(None, sys.stdin.readline)
        if not line:
            break
        if line.strip():
            t = asyncio.create_task(one(line))
            tasks.add(t)
            t.add_done_callback(tasks.discard)
    for t in background:
        t.cancel()
    if tasks:
        await asyncio.gather(*tasks)


if __name__ == "__main__":
    asyncio.run(serve())
