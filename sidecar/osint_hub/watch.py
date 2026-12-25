"""Surveillance des cartes : ré-explorer une question à intervalle régulier et signaler ce qui a changé.

Tourne uniquement quand l'application est ouverte (pas de service en arrière-plan). Une exploration
due pendant que l'application était fermée est lancée à la réouverture. Chaque passage crée une nouvelle
carte, comparée automatiquement à la précédente grâce à la mémoire ; une alerte est créée si des entités
apparaissent ou disparaissent.
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from typing import Awaitable, Callable

from .models import now_iso

SCHEMA = """
CREATE TABLE IF NOT EXISTS watches (
  id INTEGER PRIMARY KEY AUTOINCREMENT, question TEXT NOT NULL, case_id TEXT, interval_hours INTEGER,
  depth INTEGER, max_nodes INTEGER, enabled INTEGER DEFAULT 1, created_at TEXT, last_run TEXT,
  next_run TEXT, last_error TEXT
);
CREATE TABLE IF NOT EXISTS alerts (
  id INTEGER PRIMARY KEY AUTOINCREMENT, watch_id INTEGER, ts TEXT, case_id TEXT, question TEXT,
  n_new INTEGER, n_gone INTEGER, new_labels TEXT, gone_labels TEXT, read INTEGER DEFAULT 0
);
"""

INTERVALS = {"6 h": 6, "1 jour": 24, "1 semaine": 168, "1 mois": 720}


def _later(hours: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat(timespec="seconds")


class Watches:
    def __init__(self, store):
        self.store = store
        self.db = store.db
        self.db.executescript(SCHEMA)
        self._running: set[int] = set()

    def add(self, question: str, interval_hours: int = 168, case_id: str | None = None, depth: int = 2,
            max_nodes: int = 60) -> dict:
        cur = self.db.execute(
            "INSERT INTO watches(question, case_id, interval_hours, depth, max_nodes, created_at, next_run) "
            "VALUES (?,?,?,?,?,?,?)", (question, case_id, max(1, int(interval_hours)), depth, max_nodes,
                                        now_iso(), _later(int(interval_hours))))
        self.db.commit()
        return self.get(cur.lastrowid)

    def get(self, wid: int) -> dict:
        r = self.db.execute("SELECT * FROM watches WHERE id=?", (wid,)).fetchone()
        if not r:
            raise KeyError(f"surveillance inconnue : {wid}")
        return dict(r) | {"enabled": bool(r["enabled"]), "running": wid in self._running}

    def list(self) -> list[dict]:
        return [self.get(r[0]) for r in self.db.execute("SELECT id FROM watches ORDER BY id DESC")]

    def update(self, wid: int, enabled: bool | None = None, interval_hours: int | None = None) -> dict:
        if enabled is not None:
            self.db.execute("UPDATE watches SET enabled=? WHERE id=?", (int(enabled), wid))
        if interval_hours is not None:
            self.db.execute("UPDATE watches SET interval_hours=?, next_run=? WHERE id=?",
                            (int(interval_hours), _later(int(interval_hours)), wid))
        self.db.commit()
        return self.get(wid)

    def remove(self, wid: int) -> None:
        self.db.execute("DELETE FROM watches WHERE id=?", (wid,))
        self.db.commit()

    def due(self) -> list[dict]:
        rows = self.db.execute("SELECT id FROM watches WHERE enabled=1 AND next_run <= ?", (now_iso(),))
        return [self.get(r[0]) for r in rows if r[0] not in self._running]

    # --- alertes ---
    def alerts(self, unread_only: bool = False, limit: int = 100) -> list[dict]:
        sql = "SELECT * FROM alerts" + (" WHERE read=0" if unread_only else "") + " ORDER BY id DESC LIMIT ?"
        return [dict(r) | {"new_labels": json.loads(r["new_labels"]), "gone_labels": json.loads(r["gone_labels"]),
                           "read": bool(r["read"])} for r in self.db.execute(sql, (limit,))]

    def unread(self) -> int:
        return self.db.execute("SELECT COUNT(*) FROM alerts WHERE read=0").fetchone()[0]

    def mark_read(self, alert_id: int | None = None) -> None:
        if alert_id is None:
            self.db.execute("UPDATE alerts SET read=1")
        else:
            self.db.execute("UPDATE alerts SET read=1 WHERE id=?", (alert_id,))
        self.db.commit()

    def remove_alerts(self, alert_id: int | None = None) -> None:
        if alert_id is None:
            self.db.execute("DELETE FROM alerts")
        else:
            self.db.execute("DELETE FROM alerts WHERE id=?", (alert_id,))
        self.db.commit()

    # --- exécution ---
    async def run(self, wid: int, explore_fn: Callable[..., Awaitable[dict]]) -> dict | None:
        """Lance une exploration pour la surveillance ; renvoie l'alerte créée (ou None si rien n'a changé)."""
        w = self.get(wid)
        self._running.add(wid)
        try:
            out = await explore_fn(w["question"], depth=w["depth"], max_nodes=w["max_nodes"])
            if out.get("refused"):
                raise RuntimeError(out["refused"]["reason"])
            case = out["case"]
            d = case.get("diff") or {"new": [], "gone": []}
            self.db.execute("UPDATE watches SET last_run=?, next_run=?, case_id=?, last_error=NULL WHERE id=?",
                            (now_iso(), _later(w["interval_hours"]), case["id"], wid))
            alert = None
            if d["new"] or d["gone"]:
                cur = self.db.execute(
                    "INSERT INTO alerts(watch_id, ts, case_id, question, n_new, n_gone, new_labels, gone_labels) "
                    "VALUES (?,?,?,?,?,?,?,?)", (wid, now_iso(), case["id"], w["question"], len(d["new"]),
                                                 len(d["gone"]), json.dumps(d["new"]), json.dumps(d["gone"])))
                alert = self.alerts(limit=1)[0] if cur.lastrowid else None
            self.db.commit()
            return alert
        except Exception as e:  # noqa: BLE001
            # nouvel essai dans une heure, sans perdre l'intervalle prévu
            self.db.execute("UPDATE watches SET last_error=?, next_run=? WHERE id=?", (str(e)[:300], _later(1), wid))
            self.db.commit()
            return None
        finally:
            self._running.discard(wid)

    async def scheduler(self, explore_fn, on_alert: Callable[[dict], Awaitable[None]], every_s: int = 60) -> None:
        while True:
            for w in self.due():
                alert = await self.run(w["id"], explore_fn)
                if alert:
                    await on_alert(alert)
            await asyncio.sleep(every_s)
