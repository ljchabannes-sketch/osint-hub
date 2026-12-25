"""Stockage local : index (FTS5 + vecteurs), journal d'audit, rétention."""
from __future__ import annotations

import json
import os
import sqlite3
import struct
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .models import Item, now_iso

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
  uid TEXT PRIMARY KEY, source TEXT, source_id TEXT, title TEXT, snippet TEXT, url TEXT,
  entity_type TEXT, date TEXT, country TEXT, reliability TEXT, collected_at TEXT, embedding BLOB
);
CREATE VIRTUAL TABLE IF NOT EXISTS items_fts USING fts5(
  title, snippet, content='items', content_rowid='rowid', tokenize='unicode61 remove_diacritics 2'
);
CREATE TRIGGER IF NOT EXISTS items_ai AFTER INSERT ON items BEGIN
  INSERT INTO items_fts(rowid, title, snippet) VALUES (new.rowid, new.title, new.snippet);
END;
CREATE TRIGGER IF NOT EXISTS items_ad AFTER DELETE ON items BEGIN
  INSERT INTO items_fts(items_fts, rowid, title, snippet) VALUES ('delete', old.rowid, old.title, old.snippet);
END;
CREATE TRIGGER IF NOT EXISTS items_au AFTER UPDATE ON items BEGIN
  INSERT INTO items_fts(items_fts, rowid, title, snippet) VALUES ('delete', old.rowid, old.title, old.snippet);
  INSERT INTO items_fts(rowid, title, snippet) VALUES (new.rowid, new.title, new.snippet);
END;
CREATE TABLE IF NOT EXISTS audit (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, action TEXT, query TEXT,
  sources TEXT, result_count INTEGER, outcome TEXT
);
CREATE TABLE IF NOT EXISTS ai_addresses (host TEXT, parts TEXT, ts TEXT, PRIMARY KEY (host, parts));
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS memory (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, kind TEXT, question TEXT, norm TEXT, embedding BLOB,
  case_id TEXT, result_uids TEXT, summary TEXT
);
"""


def default_db_path() -> Path:
    base = os.environ.get("OSINT_HUB_DATA") or Path.home() / ".local" / "share" / "osint-hub"
    p = Path(base)
    p.mkdir(parents=True, exist_ok=True)
    return p / "osint-hub.db"


def pack(vec: list[float]) -> bytes:
    return struct.pack(f"{len(vec)}f", *vec)


def unpack(blob: bytes) -> list[float]:
    return list(struct.unpack(f"{len(blob) // 4}f", blob))


class Store:
    def __init__(self, path: str | Path | None = None):
        self.db = sqlite3.connect(str(path or default_db_path()), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        cols = {r[1] for r in self.db.execute("PRAGMA table_info(items)")}
        if "first_seen" not in cols:  # migration des bases créées avant la mémoire
            self.db.execute("ALTER TABLE items ADD COLUMN first_seen TEXT")
            self.db.execute("UPDATE items SET first_seen = collected_at")
            self.db.commit()

    # --- index ---
    def upsert(self, items: list[Item], embeddings: list[list[float]] | None = None) -> None:
        rows = []
        for i, it in enumerate(items):
            emb = pack(embeddings[i]) if embeddings else None
            rows.append((it.uid, it.source, it.source_id, it.title, it.snippet, it.url, it.entity_type,
                         it.date, it.country, it.reliability, it.collected_at, emb, it.collected_at))
        self.db.executemany(
            "INSERT INTO items (uid, source, source_id, title, snippet, url, entity_type, date, country, reliability, "
            "collected_at, embedding, first_seen) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(uid) DO UPDATE SET "
            "title=excluded.title, snippet=excluded.snippet, url=excluded.url, date=excluded.date, "
            "collected_at=excluded.collected_at, embedding=COALESCE(excluded.embedding, items.embedding)",
            rows,
        )
        self.db.commit()

    @staticmethod
    def _row_item(r: sqlite3.Row) -> Item:
        return Item(source=r["source"], source_id=r["source_id"], title=r["title"], url=r["url"],
                    entity_type=r["entity_type"], snippet=r["snippet"] or "", date=r["date"],
                    country=r["country"], reliability=r["reliability"], collected_at=r["collected_at"],
                    first_seen=r["first_seen"])

    def bm25(self, query: str, limit: int = 50) -> list[tuple[Item, float]]:
        terms = [t for t in "".join(c if c.isalnum() else " " for c in query).split() if t]
        if not terms:
            return []
        fts_q = " OR ".join(f'"{t}"' for t in terms)
        rows = self.db.execute(
            "SELECT items.*, bm25(items_fts) AS s FROM items_fts JOIN items ON items.rowid = items_fts.rowid "
            "WHERE items_fts MATCH ? ORDER BY s LIMIT ?", (fts_q, limit)).fetchall()
        return [(self._row_item(r), -r["s"]) for r in rows]

    def vectors(self) -> list[tuple[Item, list[float]]]:
        rows = self.db.execute("SELECT * FROM items WHERE embedding IS NOT NULL").fetchall()
        return [(self._row_item(r), unpack(r["embedding"])) for r in rows]

    def first_seen(self, uids: list[str]) -> dict[str, str]:
        if not uids:
            return {}
        q = ",".join("?" * len(uids))
        return {r[0]: r[1] for r in self.db.execute(f"SELECT uid, first_seen FROM items WHERE uid IN ({q})", uids)}

    def count(self) -> int:
        return self.db.execute("SELECT COUNT(*) FROM items").fetchone()[0]

    # --- audit ---
    def audit(self, action: str, query: str, sources: list[str], result_count: int, outcome: str) -> None:
        self.db.execute("INSERT INTO audit(ts, action, query, sources, result_count, outcome) VALUES (?,?,?,?,?,?)",
                        (now_iso(), action, query, json.dumps(sources), result_count, outcome))
        self.db.commit()

    def audit_log(self, limit: int = 200) -> list[dict]:
        rows = self.db.execute("SELECT * FROM audit ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) | {"sources": json.loads(r["sources"])} for r in rows]

    def export_audit(self, path: str | Path) -> int:
        log = self.audit_log(limit=10**9)
        Path(path).write_text(json.dumps(log, ensure_ascii=False, indent=2))
        return len(log)

    def clear_audit(self) -> None:
        self.db.execute("DELETE FROM audit")
        self.db.commit()

    # --- adresses écrites par l'IA (garde-fou de l'assistant, voir chat.py) ---
    def add_ai_addresses(self, rows: list[tuple[str, list[str]]]) -> None:
        ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self.db.executemany("INSERT OR REPLACE INTO ai_addresses VALUES (?,?,?)",
                            [(h, json.dumps(p, ensure_ascii=False), ts) for h, p in rows])
        self.db.commit()

    def ai_addresses(self) -> list[tuple[str, list[str]]]:
        return [(r["host"], json.loads(r["parts"])) for r in self.db.execute("SELECT host, parts FROM ai_addresses")]

    # --- rétention ---
    def get_setting(self, key: str, default: str) -> str:
        r = self.db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return r[0] if r else default

    def set_setting(self, key: str, value: str) -> None:
        self.db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (key, value))
        self.db.commit()

    def apply_retention(self) -> int:
        days = int(self.get_setting("retention_days", "90"))
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
        n = self.db.execute("DELETE FROM items WHERE collected_at < ?", (cutoff,)).rowcount
        n += self.db.execute("DELETE FROM audit WHERE ts < ?", (cutoff,)).rowcount
        n += self.db.execute("DELETE FROM memory WHERE ts < ?", (cutoff,)).rowcount
        # plus longtemps que l'index : un résultat encore présent doit rester couvert par le garde-fou
        late = (datetime.now(timezone.utc) - timedelta(days=2 * days + 1)).isoformat(timespec="seconds")
        self.db.execute("DELETE FROM ai_addresses WHERE ts < ?", (late,))
        self.db.commit()
        from .subjects import Subjects  # suivi par sujet : même durée de conservation
        n += Subjects(self).apply_retention(cutoff)
        return n

    def wipe(self) -> None:
        self.db.executescript("DELETE FROM items; DELETE FROM audit; DELETE FROM memory; DELETE FROM ai_addresses;")
        for t in ("alerts", "watches", "cases", "case_meta", "subjects"):  # tables créées par d'autres modules, si présentes
            try:
                self.db.execute(f"DELETE FROM {t}")
            except Exception:  # noqa: BLE001
                pass
        self.db.execute("INSERT INTO items_fts(items_fts) VALUES('rebuild')")  # purge les termes restés dans l'index
        self.db.commit()
        self.db.execute("VACUUM")  # efface physiquement les pages libérées du fichier
