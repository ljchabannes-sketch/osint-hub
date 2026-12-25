"""Dossiers d'enquête : une carte (nœuds + liens + notes) enregistrée localement, exportable en Markdown.

Le graphe est stocké en JSON par dossier : le front en est propriétaire (positions, notes), le moteur le
persiste et l'exporte. Chaque nœud garde sa source, son URL et sa date de collecte pour les citations.
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone

from .models import Item, now_iso
from .store import Store

CASES_SCHEMA = """
CREATE TABLE IF NOT EXISTS cases (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, created_at TEXT, updated_at TEXT, graph TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS case_meta (id TEXT PRIMARY KEY, pinned INTEGER DEFAULT 0, deleted_at TEXT);
"""
# Épingle et corbeille sont dans une table à part : une version plus ancienne de l'application lit toujours la base.
TRASH_DAYS = 30

TYPE_LABELS = {
    "organization": "Organisations", "domain": "Domaines", "contract": "Marchés publics",
    "event": "Actualités", "sanction": "Sanctions", "document": "Documents", "topic": "Sujets", "person": "Responsables publics", "account": "Réseaux sociaux", "archive": "Archives web",
    "note": "Notes", "vulnerability": "Vulnérabilités",
}


def node_from_item(it: Item, x: float = 0, y: float = 0) -> dict:
    return {"id": it.uid, "type": it.entity_type, "label": it.title, "source": it.source,
            "source_id": it.source_id, "url": it.url, "snippet": it.snippet, "date": it.date,
            "country": it.country, "reliability": it.reliability, "collected_at": it.collected_at,
            "note": "", "x": x, "y": y}


class Cases:
    def __init__(self, store: Store):
        self.db = store.db
        self.db.executescript(CASES_SCHEMA)

    def list(self, trash: bool = False) -> list[dict]:
        """Dossiers actifs, épinglés d'abord ; ou contenu de la corbeille."""
        rows = self.db.execute(
            "SELECT c.*, COALESCE(m.pinned, 0) AS pinned, m.deleted_at FROM cases c LEFT JOIN case_meta m ON m.id = c.id "
            f"WHERE m.deleted_at IS {'NOT ' if trash else ''}NULL "
            f"ORDER BY {'m.deleted_at DESC' if trash else 'pinned DESC, c.updated_at DESC'}")
        out = []
        for r in rows:
            g = json.loads(r["graph"])
            out.append({"id": r["id"], "name": r["name"], "created_at": r["created_at"],
                        "updated_at": r["updated_at"], "nodes": len(g["nodes"]), "edges": len(g["edges"]),
                        "pinned": bool(r["pinned"]), "deleted_at": r["deleted_at"]})
        return out

    def _meta(self, ids: list[str], field: str, value) -> None:
        assert field in ("pinned", "deleted_at")
        self.db.executemany(f"INSERT INTO case_meta(id, {field}) SELECT id, ? FROM cases WHERE id=? "
                            f"ON CONFLICT(id) DO UPDATE SET {field}=excluded.{field}", [(value, i) for i in ids])
        self.db.commit()

    def pin(self, cid: str, on: bool = True) -> None:
        self._meta([cid], "pinned", int(on))

    def trash(self, ids: list[str]) -> None:
        self._meta(ids, "deleted_at", now_iso())

    def restore(self, ids: list[str]) -> None:
        self._meta(ids, "deleted_at", None)

    def in_trash(self, cid: str) -> bool:
        return bool(self.db.execute("SELECT 1 FROM case_meta WHERE id=? AND deleted_at IS NOT NULL", (cid,)).fetchone())

    def empty_trash(self, older_than_days: int = 0) -> int:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=older_than_days)).isoformat(timespec="seconds")
        ids = [r[0] for r in self.db.execute("SELECT id FROM case_meta WHERE deleted_at <= ?", (cutoff,))]
        for i in ids:
            self.delete(i)
        return len(ids)

    def rename(self, cid: str, name: str) -> None:
        self.db.execute("UPDATE cases SET name=? WHERE id=?", (name.strip() or "Sans titre", cid))
        self.db.commit()

    def duplicate(self, cid: str) -> dict:
        c = self.get(cid)
        return self.save(self.create(f"{c['name']} (copie)")["id"], c["nodes"], c["edges"], summary=c.get("summary"))

    def merge(self, cid: str, nodes: list[dict], edges: list[dict]) -> dict:
        """Copie des entités et leurs liens dans un autre dossier, sans doublon, sous celles déjà présentes."""
        c = self.get(cid)
        have, links = {n["id"] for n in c["nodes"]}, {e["id"] for e in c["edges"]}
        new = [n for n in nodes if n["id"] not in have]
        if new and c["nodes"]:
            down = max(n["y"] for n in c["nodes"]) + 160 - min(n["y"] for n in new)
            new = [{**n, "y": n["y"] + down} for n in new]
        return self.save(cid, c["nodes"] + new, c["edges"] + [e for e in edges if e["id"] not in links])

    def create(self, name: str) -> dict:
        cid, ts = uuid.uuid4().hex[:12], now_iso()
        graph = {"nodes": [], "edges": []}
        self.db.execute("INSERT INTO cases(id, name, created_at, updated_at, graph) VALUES (?,?,?,?,?)", (cid, name.strip() or "Sans titre", ts, ts, json.dumps(graph)))
        self.db.commit()
        return self.get(cid)

    def get(self, cid: str) -> dict:
        r = self.db.execute("SELECT * FROM cases WHERE id=?", (cid,)).fetchone()
        if not r:
            raise KeyError(f"dossier inconnu : {cid}")
        return {"id": r["id"], "name": r["name"], "created_at": r["created_at"], "updated_at": r["updated_at"],
                **json.loads(r["graph"])}

    def save(self, cid: str, nodes: list[dict], edges: list[dict], name: str | None = None,
             summary: str | None = None, diff: dict | None = None) -> dict:
        ids = {n["id"] for n in nodes}
        edges = [e for e in edges if e["source"] in ids and e["target"] in ids]  # pas de lien orphelin
        prev = self.get(cid)
        graph = {"nodes": nodes, "edges": edges, "summary": summary if summary is not None else prev.get("summary"),
                 "diff": diff if diff is not None else prev.get("diff")}
        self.db.execute("UPDATE cases SET graph=?, updated_at=?, name=COALESCE(?, name) WHERE id=?",
                        (json.dumps(graph, ensure_ascii=False), now_iso(), name, cid))
        self.db.commit()
        return self.get(cid)

    def delete(self, cid: str) -> None:
        """Suppression définitive, avec ce qui se rapporte au dossier (alertes, synthèse mémorisée)."""
        for sql in ("DELETE FROM cases WHERE id=?", "DELETE FROM case_meta WHERE id=?", "DELETE FROM memory WHERE case_id=?",
                    "DELETE FROM alerts WHERE case_id=?", "UPDATE watches SET case_id=NULL WHERE case_id=?"):
            try:
                self.db.execute(sql, (cid,))
            except sqlite3.OperationalError:  # table d'un autre module, pas encore créée
                pass
        self.db.commit()

    def to_markdown(self, cid: str) -> str:
        c = self.get(cid)
        nodes = {n["id"]: n for n in c["nodes"]}
        cites: dict[str, int] = {}

        def cite(url: str | None) -> str:
            if not url:
                return ""
            cites.setdefault(url, len(cites) + 1)
            return f" [{cites[url]}]"

        lines = [f"# {c['name']}", "", f"Dossier créé le {c['created_at'][:10]}, mis à jour le {c['updated_at'][:10]}. "
                 f"{len(nodes)} entités, {len(c['edges'])} liens.", ""]
        by_type: dict[str, list[dict]] = {}
        for n in nodes.values():
            by_type.setdefault(n["type"], []).append(n)
        for t, ns in by_type.items():
            lines += [f"## {TYPE_LABELS.get(t, t)}", ""]
            for n in sorted(ns, key=lambda n: n["label"].lower()):
                meta = " · ".join(x for x in [n.get("source"), n.get("date") and n["date"][:10], n.get("country"),
                                              n.get("reliability")] if x)
                lines.append(f"- **{n['label']}**{cite(n.get('url'))} — {meta}")
                if n.get("snippet"):
                    lines.append(f"  - {n['snippet']}")
                if n.get("note"):
                    lines.append(f"  - *Note :* {n['note']}")
            lines.append("")
        if c["edges"]:
            lines += ["## Liens", ""]
            for e in c["edges"]:
                a, b = nodes[e["source"]]["label"], nodes[e["target"]]["label"]
                origin = {"source": "source", "suggested": "à vérifier"}.get(e.get("origin"), "ajout manuel")
                lines.append(f"- {a} → *{e.get('label') or 'lié à'}* → {b} ({origin}){cite(e.get('evidence_url'))}"
                             + (f" — {e['note']}" if e.get("note") else ""))
            lines.append("")
        if cites:
            lines += ["## Sources", ""]
            lines += [f"{i}. {u}" for u, i in sorted(cites.items(), key=lambda x: x[1])]
            lines.append("")
        if c.get("diff"):
            d = c["diff"]
            lines += [f"## Évolution depuis l'exploration du {d['previous_date']}", "",
                      f"- Nouvelles entités ({len(d['new'])}) : " + (", ".join(d["new"]) or "aucune"),
                      f"- Absentes cette fois ({len(d['gone'])}) : " + (", ".join(d["gone"]) or "aucune"),
                      f"- Retrouvées : {d['kept']}", ""]
        if c.get("summary"):
            lines += ["## Synthèse (IA)", "", c["summary"], ""]
        lines.append(f"*Export OSINT Hub du {now_iso()[:10]}. Les dates de collecte figurent dans les données du dossier.*")
        return "\n".join(lines)
