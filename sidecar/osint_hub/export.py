"""Rapport HTML autonome, export et import JSON d'un dossier, écriture dans Téléchargements.

Un dossier importé vient d'un tiers : seuls les champs connus sont repris, avec des types et tailles contrôlés,
et uniquement des adresses http(s).
"""
from __future__ import annotations

import html
import json
import os
import re
from pathlib import Path

from .models import now_iso

FORMAT = "osint-hub-case"
MAX_NODES, MAX_EDGES, MAX_BYTES = 5000, 20000, 20_000_000
ORIGINS = {"source": "établi par la source", "suggested": "à vérifier", "manual": "ajout manuel"}
EXTENSIONS = {".md", ".html", ".json", ".csv"}


def safe_url(u) -> str:
    u = str(u or "").strip()
    return u[:2048] if re.match(r"https?://", u, re.I) else ""


def downloads_dir() -> Path:
    if os.environ.get("OSINT_HUB_EXPORTS"):
        return Path(os.environ["OSINT_HUB_EXPORTS"])
    home, cfg = Path.home(), Path.home() / ".config" / "user-dirs.dirs"
    try:  # nom traduit sous Linux : « Téléchargements »
        m = re.search(r'^XDG_DOWNLOAD_DIR="\$HOME/([^"]+)"', cfg.read_text(encoding="utf-8"), re.M)
        if m and (home / m[1]).is_dir():
            return home / m[1]
    except OSError:
        pass
    return home / "Downloads" if (home / "Downloads").is_dir() else home


def save_text(filename: str, content: str) -> str:
    """Écrit un nouveau fichier (jamais d'écrasement) et renvoie son chemin."""
    p = Path(filename.replace("\\", "/").split("/")[-1])
    if p.suffix.lower() not in EXTENSIONS:
        raise ValueError("format d'export inconnu")
    stem = re.sub(r"[^\w .()-]+", "_", p.stem).strip(" ._")[:80] or "export"
    folder = downloads_dir()
    folder.mkdir(parents=True, exist_ok=True)
    for k in range(1, 1000):
        target = folder / f"{stem}{f' ({k})' if k > 1 else ''}{p.suffix.lower()}"
        try:
            with open(target, "x", encoding="utf-8", newline="") as f:
                f.write(content)
            return str(target)
        except FileExistsError:
            continue
    raise RuntimeError("trop de fichiers du même nom dans le dossier de téléchargement")


def to_json(case: dict) -> str:
    keep = {k: case.get(k) for k in ("name", "created_at", "updated_at", "nodes", "edges", "summary")}
    return json.dumps({"format": FORMAT, "version": 1, "exported_at": now_iso(), **keep}, ensure_ascii=False, indent=2)


def parse_import(text: str) -> dict:
    from .cases import TYPE_LABELS
    if len(text.encode()) > MAX_BYTES:
        raise ValueError("fichier trop volumineux")
    try:
        d = json.loads(text)
    except (json.JSONDecodeError, RecursionError):
        raise ValueError("ce fichier n'est pas un JSON valide") from None
    if not isinstance(d, dict) or d.get("format") != FORMAT or not isinstance(d.get("nodes"), list) or not isinstance(d.get("edges"), list):
        raise ValueError("ce fichier n'est pas un dossier OSINT Hub")
    if len(d["nodes"]) > MAX_NODES or len(d["edges"]) > MAX_EDGES:
        raise ValueError("dossier trop volumineux")

    def s(o, k, n=300):
        return str(o.get(k) if o.get(k) is not None else "")[:n]

    def num(v):
        return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and abs(v) < 1e6 else 0.0
    nodes, edges = {}, {}
    for n in d["nodes"]:
        if not isinstance(n, dict) or not s(n, "id") or not s(n, "label"):
            continue
        nodes[s(n, "id")] = {
            "id": s(n, "id"), "type": n["type"] if isinstance(n.get("type"), str) and n["type"] in TYPE_LABELS else "topic",
            "label": s(n, "label", 500), "source": s(n, "source", 60) or "manual", "source_id": s(n, "source_id"),
            "url": safe_url(n.get("url")), "snippet": s(n, "snippet", 4000), "date": s(n, "date", 40) or None,
            "country": s(n, "country", 60) or None, "note": s(n, "note", 20000), "collected_at": s(n, "collected_at", 40),
            "reliability": n.get("reliability") if n.get("reliability") in ("official", "community", "unverified") else "unverified",
            "x": num(n.get("x")), "y": num(n.get("y"))}
    for e in d["edges"]:
        if isinstance(e, dict) and s(e, "id") and s(e, "source") in nodes and s(e, "target") in nodes:
            edges[s(e, "id")] = {"id": s(e, "id"), "source": s(e, "source"), "target": s(e, "target"), "label": s(e, "label"),
                                 "origin": e.get("origin") if e.get("origin") in ("source", "manual", "suggested") else "suggested",
                                 "evidence_url": safe_url(e.get("evidence_url")), "note": s(e, "note", 20000)}
    return {"name": s(d, "name", 200) or "Dossier importé", "nodes": list(nodes.values()), "edges": list(edges.values()),
            "summary": s(d, "summary", 100_000) or None}


COLORS = {"organization": "#4a6fb5", "domain": "#3f7d5c", "contract": "#a0773a", "event": "#7564a3", "sanction": "#b04d3c",
          "document": "#5f7f90", "vulnerability": "#a4485a", "archive": "#786c55", "topic": "#6d7178", "person": "#3f8f95", "account": "#a0628f", "note": "#94843f"}


def _svg(nodes: list[dict], edges: list[dict]) -> str:
    if len(nodes) < 2:
        return ""
    xs, ys = [n["x"] for n in nodes], [n["y"] for n in nodes]
    x0, y0, w, h = min(xs) - 120, min(ys) - 60, max(xs) - min(xs) + 240, max(ys) - min(ys) + 120
    pos, r = {n["id"]: (n["x"], n["y"]) for n in nodes}, max(w, h) / 220
    out = [f'<svg viewBox="{x0:.0f} {y0:.0f} {w:.0f} {h:.0f}" role="img" aria-label="Carte des entités et des liens">']
    for e in edges:
        (a, b), (c, d) = pos[e["source"]], pos[e["target"]]
        dash = f' stroke-dasharray="{r * 2:.1f}"' if e.get("origin") == "suggested" else ""
        out.append(f'<line x1="{a:.0f}" y1="{b:.0f}" x2="{c:.0f}" y2="{d:.0f}" stroke="#aaa" stroke-width="{r / 4:.1f}"{dash}/>')
    for n in nodes:
        label = n["label"][:32] + ("…" if len(n["label"]) > 32 else "")
        out.append(f'<circle cx="{n["x"]:.0f}" cy="{n["y"]:.0f}" r="{r:.1f}" fill="{COLORS.get(n["type"], "#777")}"><title>{html.escape(n["label"])}</title></circle>'
                   f'<text x="{n["x"] + r * 1.5:.0f}" y="{n["y"] + r * .7:.0f}" font-size="{r * 2:.1f}">{html.escape(label)}</text>')
    return "".join(out) + "</svg>"


def _rich(text: str) -> str:
    """Titres, puces et gras de la synthèse. Le texte est échappé d'abord : aucune balise ne peut venir de l'IA."""
    out = []
    for line in html.escape(text).split("\n"):
        line = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", line)
        if m := re.match(r"#{1,4}\s+(.*)", line):
            out.append(f"<h3>{m[1]}</h3>")
        elif m := re.match(r"\s*[-*•]\s+(.*)", line):
            out.append(f'<p class="li">• {m[1]}</p>')
        elif line.strip():
            out.append(f"<p>{line}</p>")
    return "".join(out)


CSS = """body{font:15px/1.55 system-ui,sans-serif;max-width:900px;margin:40px auto;padding:0 20px;color:#1b1c1f}
h1{font-size:26px;margin-bottom:4px}h2{font-size:18px;margin-top:34px;border-bottom:1px solid #ddd;padding-bottom:4px}
.m{color:#666;font-size:13px}.sum p{margin:6px 0}.sum h3{font-size:15px;margin:14px 0 4px}.li{padding-left:14px}svg{width:100%;max-height:640px;border:1px solid #ddd}svg text{fill:#333}
table{border-collapse:collapse;width:100%;font-size:13px}td,th{border-bottom:1px solid #ddd;padding:6px;text-align:left;vertical-align:top}
li{margin:6px 0;overflow-wrap:anywhere}.v{color:#9a5b00}@media print{body{margin:0}h2{break-after:avoid}tr,li{break-inside:avoid}}"""


def to_html(case: dict) -> str:
    """Un seul fichier, sans script ni ressource externe : lisible hors ligne et imprimable en PDF."""
    from .cases import TYPE_LABELS
    esc = lambda v: html.escape(str(v or ""))  # noqa: E731
    nodes = {n["id"]: n for n in case["nodes"]}
    cites: dict[str, int] = {}

    def cite(url) -> str:
        u = safe_url(url)
        if not u:
            return ""
        cites.setdefault(u, len(cites) + 1)
        return f' <a href="#s{cites[u]}">[{cites[u]}]</a>'
    todo = sum(e.get("origin") == "suggested" for e in case["edges"])
    out = [f'<!DOCTYPE html><html lang="fr"><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" '
           f'content="default-src \'none\'; style-src \'unsafe-inline\'"><title>{esc(case["name"])}</title><style>{CSS}</style></head><body>',
           f'<h1>{esc(case["name"])}</h1><p class="m">Mis à jour le {esc(case["updated_at"][:10])} · {len(nodes)} entités · {len(case["edges"])} liens'
           + (f' · <span class="v">{todo} liens à vérifier</span>' if todo else "") + "</p>"]
    if case.get("summary"):
        out.append(f'<h2>Synthèse (rédigée par une IA, à relire)</h2><div class="sum">{_rich(case["summary"])}</div>')
    out.append("<h2>Carte</h2>" + _svg(case["nodes"], case["edges"]))
    dated = sorted((n for n in nodes.values() if n.get("date")), key=lambda n: n["date"])
    if dated:
        out.append("<h2>Chronologie</h2><table>" + "".join(
            f'<tr><td>{esc(n["date"][:10])}</td><td>{esc(n["label"])}{cite(n.get("url"))}</td></tr>' for n in dated) + "</table>")
    for t in dict.fromkeys(n["type"] for n in nodes.values()):
        out.append(f"<h2>{esc(TYPE_LABELS.get(t, t))}</h2><ul>")
        for n in sorted((n for n in nodes.values() if n["type"] == t), key=lambda n: n["label"].lower()):
            meta = " · ".join(esc(x) for x in (n.get("source"), (n.get("date") or "")[:10], n.get("country")) if x)
            out.append(f'<li><b>{esc(n["label"])}</b>{cite(n.get("url"))} <span class="m">{meta}</span>'
                       + (f'<br>{esc(n["snippet"])}' if n.get("snippet") else "") + (f'<br><i>Note : {esc(n["note"])}</i>' if n.get("note") else "") + "</li>")
        out.append("</ul>")
    if case["edges"]:
        out.append("<h2>Liens</h2><table><tr><th>De</th><th>Relation</th><th>Vers</th><th>Origine</th></tr>")
        for e in case["edges"]:
            o = e.get("origin")
            out.append(f'<tr><td>{esc(nodes[e["source"]]["label"])}</td><td>{esc(e.get("label") or "lié à")}{cite(e.get("evidence_url"))}'
                       + (f'<br><span class="m">{esc(e["note"])}</span>' if e.get("note") else "")
                       + f'</td><td>{esc(nodes[e["target"]]["label"])}</td><td{" class=v" if o == "suggested" else ""}>{ORIGINS.get(o, "ajout manuel")}</td></tr>')
        out.append("</table>")
    if cites:
        out.append("<h2>Sources</h2><ol>" + "".join(
            f'<li id="s{k}"><a href="{esc(u)}" rel="noreferrer">{esc(u)}</a></li>' for u, k in cites.items()) + "</ol>")
    out.append(f'<p class="m">Export OSINT Hub du {now_iso()[:10]}.</p></body></html>')
    return "\n".join(out)
