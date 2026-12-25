from __future__ import annotations

import argparse
import asyncio
import json

from . import __version__
from .rpc import Api, serve


def main() -> None:
    p = argparse.ArgumentParser(prog="osint-hub", description="Enquête en sources ouvertes, locale et sourcée.")
    p.add_argument("--version", action="version", version=f"OSINT Hub {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("tui", help="interface dans le terminal, au clavier")
    s = sub.add_parser("search", help="recherche ponctuelle")
    s.add_argument("query")
    s.add_argument("--source", action="append")
    s.add_argument("--offline", action="store_true", help="index local uniquement")
    s.add_argument("--json", action="store_true")
    sub.add_parser("sources", help="bases interrogées")
    sub.add_parser("audit", help="journal des recherches")
    sub.add_parser("serve", help="JSON-RPC sur stdio (utilisé par l'app)")
    a = p.parse_args()

    if a.cmd == "serve":
        asyncio.run(serve())
        return
    if a.cmd == "tui":
        from .tui import run
        run()
        return
    from .tui import clean  # un résultat ne doit pas pouvoir piloter le terminal
    api = Api()
    if a.cmd == "search":
        r = asyncio.run(api.search(a.query, {"sources": a.source}, live=not a.offline))
        if a.json:
            print(json.dumps(r, ensure_ascii=False, indent=2))
            return
        if r["refused"]:
            print(f"Refusé : {r['refused']['reason']}\nAlternative : {r['refused']['alternative']}")
            return
        for it in r["items"]:
            print(f"[{it['source']}/{it['reliability']}] {clean(it['title'])}\n    {clean(it['snippet'])}\n    {clean(it['url'])}  ({clean(it['date'])})")
        for name, err in r["errors"].items():
            print(f"! {name} : {clean(err)}")
    elif a.cmd == "sources":
        for s in asyncio.run(api.sources()):
            print(f"{s['name']:14} {s['reliability']:11} {s['license']}")
    elif a.cmd == "audit":
        for e in asyncio.run(api.audit_log(50)):
            print(f"{e['ts']}  {e['outcome']:8} {e['query']!r}  {','.join(e['sources'])}  ({e['result_count']})")


if __name__ == "__main__":
    main()
