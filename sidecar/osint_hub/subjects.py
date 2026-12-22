"""Suivi par sujet (principe repris de « memory_beta ») : la mémoire est rangée par sujet, pas par formulation.

« airbus.com est-il en ligne ? » et « parle-moi de airbus.com » désignent le même sujet. Pour chaque sujet :
nombre de fois vu, toutes les formulations, contexte d'enquête et dernier état connu. Quand on y revient,
l'état est revérifié aussitôt et ce qui a changé est signalé, ainsi qu'un changement de contexte.

État d'un domaine : DNS, adresses IP, ports déjà indexés (Shodan InternetDB, aucun scan) et réponse HTTP de la
page d'accueil (robots.txt respecté). Pour les autres sujets : l'ensemble des résultats de recherche.
"""
from __future__ import annotations

import json
import re

from .memory import normalize
from .models import now_iso
from .store import Store

SCHEMA = """
CREATE TABLE IF NOT EXISTS subjects (
  key TEXT PRIMARY KEY, kind TEXT, times_seen INTEGER, phrasings TEXT, context TEXT,
  state TEXT, proof TEXT, first_seen TEXT, last_seen TEXT
);
"""

# formules sans valeur pour identifier le sujet (reprises et complétées de memory_beta)
FILLERS = ["c'est quoi", "c est quoi", "est-ce que", "est ce que", "dis moi", "dis-moi", "tu peux me dire",
           "s'il te plait", "stp", "est en ligne", "est-il en ligne", "enqueter sur", "parle moi de", "parle-moi de",
           "infos sur", "informations sur", "tu connais", "c quoi", "qui est", "que sait-on de", "que sait on de"]
STOPWORDS = {"le", "la", "les", "l", "un", "une", "de", "des", "du", "d", "sur", "site", "il", "elle", "est", "ce",
             "c", "et", "a", "au", "aux", "en", "pour", "the", "of"}
DOMAIN = re.compile(r"\b((?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24})\b")


def subject_of(question: str) -> tuple[str, str]:
    """(clé, type) : le domaine cité s'il y en a un, sinon la question sans les formules ni mots vides."""
    q = normalize(question)
    m = DOMAIN.search(q.replace("https://", " ").replace("http://", " "))
    if m:
        return m.group(1).removeprefix("www."), "domain"
    for f in FILLERS:
        q = q.replace(f, " ")
    words = [w for w in re.split(r"[^\w-]+", q) if w and w not in STOPWORDS]
    return " ".join(words) or normalize(question), "topic"


async def domain_state(domain: str, reader=None) -> tuple[dict, str]:
    """État observable d'un domaine et la preuve correspondante (sources citées)."""
    from . import live
    from .web import WebReader

    state: dict = {"resolves": False, "ips": [], "ports": [], "http": None}
    try:
        h = await live.host(domain)
        state["ips"] = sorted(h["dns"].get("A", []) + h["dns"].get("AAAA", []))
        state["resolves"] = bool(state["ips"])
        state["ports"] = sorted({p for x in h["hosts"] for p in x.get("ports", [])})
    except Exception as e:  # noqa: BLE001
        state["dns_error"] = str(e)[:120]
    if state["resolves"]:
        page = await (reader or WebReader()).fetch(f"https://{domain}/")
        state["http"] = "page lue" if page else "lecture refusée ou impossible (robots.txt, erreur)"
        if page:
            state["title"] = page["title"][:120]
    proof = "Google DNS, Shodan InternetDB (aucun scan), page d'accueil (robots.txt respecté)"
    return state, proof


def describe(state: dict, kind: str) -> str:
    if kind == "domain":
        if not state.get("resolves"):
            return "ne résout vers aucune adresse (hors ligne ou inexistant)"
        s = f"résout vers {', '.join(state['ips'][:4])}"
        ports = state.get("ports") or []
        if ports:
            s += f" ; ports indexés {', '.join(map(str, ports))}" if len(ports) <= 10 else \
                 f" ; {len(ports)} ports indexés (souvent un CDN qui répond sur tous les ports)"
        if state.get("http"):
            s += f" ; accueil : {state['http']}"
        return s
    return f"{len(state.get('results', []))} résultats"


def changes(old: dict, new: dict, kind: str) -> list[str]:
    out = []
    if kind == "domain":
        if old.get("resolves") != new.get("resolves"):
            out.append("le domaine " + ("résout de nouveau" if new.get("resolves") else "ne résout plus"))
        for k, label in (("ips", "adresses IP"), ("ports", "ports indexés")):
            a, b = set(old.get(k, [])), set(new.get(k, []))
            if a != b:
                def short(xs: set) -> str:
                    xs = sorted(xs, key=lambda v: (len(str(v)), str(v)))
                    return ", ".join(map(str, xs[:8])) + (f" (+{len(xs) - 8})" if len(xs) > 8 else "")
                out.append(f"{label} : " + "; ".join(filter(None, [f"+ {short(b - a)}" if b - a else "",
                                                                    f"- {short(a - b)}" if a - b else ""])))
        if old.get("http") != new.get("http"):
            out.append(f"page d'accueil : {old.get('http') or '?'} → {new.get('http') or '?'}")
        if old.get("title") and new.get("title") and old["title"] != new["title"]:
            out.append(f"titre de la page : « {old['title']} » → « {new['title']} »")
    else:
        a, b = set(old.get("results", [])), set(new.get("results", []))
        if b - a:
            out.append(f"{len(b - a)} résultat(s) nouveau(x)")
        if a - b:
            out.append(f"{len(a - b)} résultat(s) disparu(s)")
    return out


class Subjects:
    def __init__(self, store: Store):
        self.db = store.db
        self.db.executescript(SCHEMA)

    def get(self, key: str) -> dict | None:
        r = self.db.execute("SELECT * FROM subjects WHERE key=?", (key,)).fetchone()
        if not r:
            return None
        ph = [p if isinstance(p, dict) else {"q": p, "ts": r["last_seen"]} for p in json.loads(r["phrasings"])]
        return dict(r) | {"phrasings": ph, "state": json.loads(r["state"] or "{}")}

    async def track(self, question: str, context: str = "", result_uids: list[str] | None = None,
                    reader=None, live: bool = False) -> dict:
        """`live=False` (par défaut) : aucune requête réseau, l'état d'un domaine n'est pas revérifié."""
        key, kind = subject_of(question)
        old = self.get(key)
        checked = True
        if kind == "domain" and live:
            state, proof = await domain_state(key, reader)
        elif kind == "domain":
            checked = False
            state = old["state"] if old else {}
            proof = (old["proof"] if old else "") + " — non revérifié (sources en direct désactivées)"
        else:
            state, proof = {"results": sorted(result_uids or [])}, "résultats de la recherche fédérée"
        diff = changes(old["state"], state, kind) if old and checked else []
        ts = now_iso()
        phrasings = [p for p in (old["phrasings"] if old else []) if p["q"] != question] + [{"q": question, "ts": ts}]
        phrasings = phrasings[-20:]
        out = {
            "key": key, "kind": kind, "known": bool(old), "times_seen": (old["times_seen"] if old else 0) + 1,
            "phrasings": [p["q"] for p in phrasings], "checked": checked,
            "now": describe(state, kind) if state else "état inconnu (pas encore vérifié)", "proof": proof,
            "before": describe(old["state"], kind) if old else None, "last_seen": old["last_seen"] if old else None,
            "changes": diff, "previous_context": old["context"] if old else None,
            "context_changed": bool(old and old["context"] and context and old["context"] != context),
        }
        self.db.execute(
            "INSERT INTO subjects(key, kind, times_seen, phrasings, context, state, proof, first_seen, last_seen) "
            "VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(key) DO UPDATE SET times_seen=excluded.times_seen, "
            "phrasings=excluded.phrasings, context=COALESCE(NULLIF(excluded.context,''), subjects.context), "
            "state=excluded.state, proof=excluded.proof, last_seen=excluded.last_seen",
            (key, kind, out["times_seen"], json.dumps(phrasings, ensure_ascii=False), context,
             json.dumps(state, ensure_ascii=False), proof, ts, ts))
        self.db.commit()
        return out

    def list(self, limit: int = 50) -> list[dict]:
        rows = self.db.execute("SELECT key, kind, times_seen, context, last_seen FROM subjects "
                               "ORDER BY last_seen DESC LIMIT ?", (limit,))
        return [dict(r) for r in rows]

    def forget(self, key: str) -> None:
        self.db.execute("DELETE FROM subjects WHERE key=?", (key,))
        self.db.commit()

    def forget_question(self, question: str) -> None:
        """Retire une formulation ; le sujet disparaît s'il n'en reste aucune."""
        key, _ = subject_of(question)
        old = self.get(key)
        if not old:
            return
        rest = [p for p in old["phrasings"] if normalize(p["q"]) != normalize(question)]
        if rest:
            self.db.execute("UPDATE subjects SET phrasings=? WHERE key=?", (json.dumps(rest, ensure_ascii=False), key))
        else:
            self.db.execute("DELETE FROM subjects WHERE key=?", (key,))
        self.db.commit()

    def apply_retention(self, cutoff: str) -> int:
        """Supprime les sujets non revus depuis `cutoff` et les formulations plus anciennes que `cutoff`."""
        n = self.db.execute("DELETE FROM subjects WHERE last_seen < ?", (cutoff,)).rowcount
        for key in [r["key"] for r in self.db.execute("SELECT key FROM subjects")]:
            old = self.get(key)
            rest = [p for p in old["phrasings"] if p["ts"] >= cutoff]
            if len(rest) != len(old["phrasings"]):
                self.db.execute("UPDATE subjects SET phrasings=? WHERE key=?", (json.dumps(rest, ensure_ascii=False), key))
        self.db.commit()
        return n
