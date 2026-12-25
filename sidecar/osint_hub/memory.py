"""Mémoire des enquêtes : retrouver une question déjà posée (identique ou proche par le sens) et son contexte.

Tout reste local. Sert à : signaler « déjà cherché le … », rouvrir l'ancienne carte, et comparer une
nouvelle exploration à la précédente (entités apparues ou disparues, synthèse « ce qui a changé »).
"""
from __future__ import annotations

import json
import unicodedata
from datetime import datetime, timezone

from .models import now_iso
from .search.embed import cosine
from .store import Store, pack, unpack

SIMILAR = 0.80  # seuil de similarité sémantique entre deux questions


def normalize(q: str) -> str:
    t = unicodedata.normalize("NFKD", q.lower())
    return " ".join("".join(c for c in t if not unicodedata.combining(c)).split())


def _age_days(ts: str) -> int:
    return (datetime.now(timezone.utc) - datetime.fromisoformat(ts)).days


class Memory:
    def __init__(self, store: Store, embedder):
        self.db = store.db
        self.embedder = embedder

    def reindex(self) -> None:
        rows = self.db.execute("SELECT id, question FROM memory").fetchall()
        if rows:
            vecs = self.embedder.embed([r["question"] for r in rows])
            self.db.executemany("UPDATE memory SET embedding=? WHERE id=?", [(pack(v), r["id"]) for v, r in zip(vecs, rows)])
            self.db.commit()

    def record(self, kind: str, question: str, result_uids: list[str], case_id: str | None = None,
               summary: str | None = None) -> None:
        emb = pack(self.embedder.embed([question])[0])
        self.db.execute("INSERT INTO memory(ts, kind, question, norm, embedding, case_id, result_uids, summary) "
                        "VALUES (?,?,?,?,?,?,?,?)", (now_iso(), kind, question, normalize(question), emb, case_id,
                                                     json.dumps(result_uids), summary))
        self.db.commit()

    def similar(self, question: str, kind: str | None = None, limit: int = 5) -> list[dict]:
        """Questions passées proches, la plus récente d'abord pour chaque question distincte."""
        qv, qn = self.embedder.embed([question])[0], normalize(question)
        sql = "SELECT * FROM memory" + (" WHERE kind=?" if kind else "") + " ORDER BY id DESC LIMIT 2000"
        seen, out = set(), []
        for r in self.db.execute(sql, (kind,) if kind else ()):
            sim = 1.0 if r["norm"] == qn else cosine(qv, unpack(r["embedding"]))
            key = (r["norm"], r["kind"])
            if sim < SIMILAR or key in seen:
                continue
            seen.add(key)
            out.append({"id": r["id"], "ts": r["ts"], "age_days": _age_days(r["ts"]), "kind": r["kind"],
                        "question": r["question"], "similarity": round(sim, 3), "exact": r["norm"] == qn,
                        "case_id": r["case_id"], "n_results": len(json.loads(r["result_uids"] or "[]")),
                        "summary": r["summary"]})
        out.sort(key=lambda m: (-m["exact"], -m["similarity"], m["age_days"]))
        return out[:limit]

    def recent(self, limit: int = 20) -> list[dict]:
        rows = self.db.execute("SELECT id, ts, kind, question, case_id, result_uids FROM memory "
                               "WHERE id IN (SELECT MAX(id) FROM memory GROUP BY norm, kind) ORDER BY id DESC LIMIT ?",
                               (limit,))
        return [{"id": r["id"], "ts": r["ts"], "kind": r["kind"], "question": r["question"], "case_id": r["case_id"],
                 "n_results": len(json.loads(r["result_uids"] or "[]"))} for r in rows]

    def forget(self, memory_id: int) -> None:
        self.db.execute("DELETE FROM memory WHERE norm = (SELECT norm FROM memory WHERE id=?)", (memory_id,))
        self.db.commit()
