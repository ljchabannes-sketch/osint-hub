"""OSINT Hub dans le terminal : même moteur, même base et même garde-fou que l'application de bureau.

    osint-hub tui

Tout texte venu d'une source ou de l'IA passe par `clean` : il s'affiche tel quel, jamais comme une mise en forme ni
comme une commande pour le terminal.
"""
from __future__ import annotations

import asyncio
import os
import re
import subprocess
import sys
import uuid
import webbrowser

from rich.text import Text
from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.theme import Theme
from textual.widgets import Button, ContentSwitcher, DataTable, Footer, Input, Label, RichLog, Static, Tree

from . import __version__
from .cases import TRASH_DAYS, TYPE_LABELS

LOGO = r"""
  ██████  ███████ ██ ███    ██ ████████     ██   ██ ██    ██ ██████
 ██    ██ ██      ██ ████   ██    ██        ██   ██ ██    ██ ██   ██
 ██    ██ ███████ ██ ██ ██  ██    ██        ███████ ██    ██ ██████
 ██    ██      ██ ██ ██  ██ ██    ██        ██   ██ ██    ██ ██   ██
  ██████  ███████ ██ ██   ████    ██        ██   ██  ██████  ██████"""
CODES = {"organization": "ORG", "domain": "DOM", "contract": "MP", "event": "ACT", "sanction": "SAN", "document": "DOC",
         "vulnerability": "CVE", "archive": "ARC", "topic": "SUJ", "person": "PERS", "account": "RES", "note": "NOTE"}
RELIABILITY = {"official": "officiel", "community": "communautaire", "unverified": "non vérifié"}
VIEWS = {"home": ("h", "Accueil"), "search": ("r", "Recherche"), "cases": ("d", "Dossiers"), "chat": ("a", "Assistant"),
         "domain": ("n", "Nom de domaine"), "sources": ("s", "Sources"), "log": ("j", "Journal")}
ABOUT = {"search": "interroge toutes les sources ouvertes en parallèle", "cases": "vos enquêtes, leurs entités et leurs liens",
         "chat": "pose une question, l'IA enquête et cite ses sources",
         "domain": "enregistrement, DNS, services exposés, protection des e-mails",
         "sources": "les bases interrogées et leur licence", "log": "ce qui a été cherché, quand et où"}


def _theme(name: str, main: str, back: str, text: str) -> Theme:
    return Theme(name=name, primary=main, secondary=main, accent=main, foreground=text, background=back, surface=back,
                 panel=back, dark=True)


THEMES = [_theme("vert", "#4ade80", "#060a07", "#c9e8d0"), _theme("ambre", "#f0b040", "#0b0803", "#ecdcbc"),
          _theme("bleu", "#6b9cff", "#0b0d12", "#dfe3ea")]


def clean(s, limit: int = 2000) -> str:
    """Texte sans caractères de contrôle (une source ne doit pas pouvoir piloter le terminal)."""
    s = re.sub(r"[\r\n\t]+", " ", str(s if s is not None else ""))
    return re.sub(r"[\x00-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2066-\u2069]", "", s)[:limit]


# Tout ce qu'un terminal peut rendre cliquable. Un nom de domaine seul (« airbus.com ») reste lisible : c'est une donnée d'enquête.
LINK = re.compile(r"""(?ix)
    (?: [a-z][a-z0-9+.-]{0,20}:// | mailto: | (?:www|ftp)[a-z0-9-]{0,20}\. ) \S+   # schéma, www., www2., ftp.
  | [\w.+-]{1,64} @ (?:[\w-]{1,63}\.)+ [^\W\d_]{2} \S*                           # adresse e-mail
  | (?:[\w-]{1,63}\.)+ [^\W\d_][\w-]{1,62} \.? (?: :\d | [/?\#]\S*\w ) \S*  # domaine suivi d'un chemin, d'un port…
""")


def safe_reply(reply: str, urls: set[str]) -> str:
    """Réponse de l'IA : beaucoup de terminaux rendent les adresses cliquables, on ne garde que celles des sources."""
    bare = {u.split("://", 1)[-1] for u in urls}

    def keep(m: re.Match) -> str:
        url = m.group(0).rstrip(".,;:!?)]»\"'")
        return m.group(0) if url in urls or url in bare else "[adresse non vérifiée]"
    text = "\n".join(clean(line) for line in reply.split("\n"))
    # sans \b : un terminal rend aussi cliquable une adresse collée à « _ », à un chiffre ou à une lettre accentuée
    return LINK.sub(keep, text)


def is_web(url) -> bool:
    return bool(re.match(r"https?://[^\s]+$", url or ""))


def open_url(url: str) -> None:
    if getattr(sys, "frozen", False) and sys.platform.startswith("linux"):
        # l'exécutable autonome impose ses propres bibliothèques : le navigateur doit retrouver celles du système
        env = {k: v for k, v in os.environ.items() if k not in ("LD_LIBRARY_PATH", "LD_LIBRARY_PATH_ORIG")}
        if old := os.environ.get("LD_LIBRARY_PATH_ORIG"):
            env["LD_LIBRARY_PATH"] = old
        subprocess.Popen(["xdg-open", url], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    else:
        webbrowser.open(url)


class Log(RichLog):
    """Texte qui occupe toute la largeur."""

    def write(self, content, width=None, expand=True, shrink=True, scroll_end=None, animate=False):
        return super().write(content, width, expand, shrink, scroll_end, animate)


class Ask(ModalScreen):
    """Question courte : un texte à saisir, ou une confirmation."""
    BINDINGS = [Binding("escape", "close", "Annuler")]

    def __init__(self, title: str, value: str | None = None):
        super().__init__()
        self.title_, self.value = title, value

    def compose(self) -> ComposeResult:
        with Vertical(id="ask"):
            yield Label(Text(self.title_))
            if self.value is not None:
                yield Input(self.value)
            with Horizontal():
                yield Button("Valider", id="ok", variant="primary")
                yield Button("Annuler", id="no")

    def action_close(self) -> None:
        self.dismiss(None)

    @on(Input.Submitted)
    def _enter(self, e: Input.Submitted) -> None:
        e.stop()
        self.dismiss(e.value.strip() or None)

    @on(Button.Pressed)
    def _button(self, e: Button.Pressed) -> None:
        e.stop()
        ok = e.button.id == "ok"
        self.dismiss((self.query_one(Input).value.strip() or None if self.value is not None else "oui") if ok else None)


class OsintHub(App):
    TITLE = "OSINT Hub"
    ENABLE_COMMAND_PALETTE = False
    CSS = """
    Screen { overflow: hidden; } * { scrollbar-size: 1 1; }
    #views { height: 1fr; }
    #bar { height: 1; background: $primary 15%; padding: 0 1; }
    #logo { color: $primary; height: auto; text-style: bold; }
    #home { padding: 1 2; }
    Input { border: tall $primary 40%; } Input:focus { border: tall $primary; }
    DataTable { height: 1fr; } DataTable > .datatable--cursor { background: $primary 30%; }
    #detail { height: 7; border-top: solid $primary 40%; padding: 0 1; }
    .status { height: auto; max-height: 3; padding: 0 1; color: $text-muted; }
    #cases Horizontal { height: 1fr; } #case-list { width: 45%; } #tree { width: 1fr; border-left: solid $primary 40%; padding: 0 1; }
    #answer, #facts { height: 1fr; padding: 0 1; }
    Ask { align: center middle; background: $background 60%; }
    #ask { width: 64; height: auto; border: round $primary; padding: 1 2; background: $background; }
    #ask Horizontal { height: auto; margin-top: 1; } #ask Button { margin-right: 2; }
    """
    BINDINGS = [
        *[Binding(k, f"go('{v}')", label, show=False) for v, (k, label) in VIEWS.items()],
        Binding("v", "open", "Voir la source"), Binding("m", "keep", "Mettre au dossier"),
        Binding("x", "explore", "eXplorer"), Binding("c", "new_case", "Créer"), Binding("e", "export", "Exporter"),
        Binding("delete", "trash", "Corbeille"), Binding("u", "restore", "Remettre"),
        Binding("p", "deep", "Profond"), Binding("k", "stop", "Stopper"),
        Binding("t", "tint", "Teinte"), Binding("q", "quit", "Quitter"),
        Binding("slash", "type", "Écrire", key_display="/"), Binding("escape", "leave", "Lettres", show=False, priority=True),
    ]
    # Actions propres à une vue : le pied de page ne montre que celles qui servent.
    ONLY = {"open": ("search",), "keep": ("search",), "explore": ("search",), "new_case": ("cases",), "export": ("cases",),
            "trash": ("cases",), "restore": ("cases",), "deep": ("chat",), "stop": ("chat", "search"),
            "type": ("search", "chat", "domain")}

    def __init__(self, api=None):
        super().__init__()
        self.api = api
        self.items: list[dict] = []
        self.case_id: str | None = None      # dossier actif : reçoit les résultats, accompagne les questions
        self.trashed: list[str] = []
        self.history: list[dict] = []
        self.deep = False
        self.jobs = {"search": "", "chat": ""}  # travail en cours dans chaque vue
        self.arrived: dict[str, str] = {}
        self.rows: list[dict] = []

    # --- écran ---
    def compose(self) -> ComposeResult:
        yield Static(id="bar")
        with ContentSwitcher(initial="home", id="views"):
            with VerticalScroll(id="home"):
                yield Static(LOGO, id="logo", markup=False)
                yield Static(id="welcome")
            with Vertical(id="search"):
                yield Input(placeholder="Organisation, domaine, marché, élu ou dirigeant, sujet…  (Entrée pour chercher)", id="q")
                yield Static(id="found", classes="status")
                yield DataTable(id="results", cursor_type="row", zebra_stripes=True)
                yield Static(id="detail")
            with Vertical(id="cases"):
                with Horizontal():
                    yield DataTable(id="case-list", cursor_type="row")
                    yield Tree("", id="tree")
                yield Static(id="case-info", classes="status")
            with Vertical(id="chat"):
                yield Log(id="answer", wrap=True, markup=False, min_width=20)
                yield Static(id="working", classes="status")
                yield Input(placeholder="Votre question…", id="ask-ai")
            with Vertical(id="domain"):
                yield Input(placeholder="exemple.org", id="d")
                yield Log(id="facts", wrap=True, markup=False, min_width=20, auto_scroll=False)
            with Vertical(id="sources"):
                yield DataTable(id="source-list", cursor_type="row", zebra_stripes=True)
            with Vertical(id="log"):
                yield DataTable(id="audit", cursor_type="row", zebra_stripes=True)
        yield Footer(compact=True)

    async def on_mount(self) -> None:
        for t in THEMES:
            self.register_theme(t)
        self.theme = "vert"
        self.query_one("#results", DataTable).add_columns("Type", "Titre", "Source", "Date")
        self.query_one("#case-list", DataTable).add_columns("", "Dossier", "Entités", "Modifié")
        self.query_one("#source-list", DataTable).add_columns("Source", "Fiabilité", "Clé", "Licence")
        self.query_one("#audit", DataTable).add_columns("Quand", "Action", "Demande", "Résultats", "Issue")
        self.query_one("#welcome", Static).update("\n  Chargement du moteur…")
        self.start()

    @work(exclusive=True, group="start")
    async def start(self) -> None:
        if self.api is None:
            from .rpc import Api
            from .search.embed import local_embedder
            model = await asyncio.to_thread(local_embedder)
            self.api = Api(embedder=model)
            if not model:
                self.fetch_model()
            self.api.store.apply_retention()
            self.api.cases.empty_trash(TRASH_DAYS)
        self.api.notify = self.on_engine
        name = self.api.store.get_setting("tui_theme", "vert")
        self.theme = name if name in {t.name for t in THEMES} else "vert"
        cid = self.api.store.get_setting("tui_case", "")
        self.case_id = cid if cid in {c["id"] for c in self.api.cases.list()} else None
        self.show_home()

    @work(group="model")
    async def fetch_model(self) -> None:
        from .rpc import load_model
        self.notify_("Premier lancement : le modèle de recherche par sens se télécharge (220 Mo). Tout le reste marche déjà.")
        await load_model(self.api)
        self.notify_("Modèle prêt : la recherche par sens est active.")

    def ready(self) -> bool:
        if self.api is None:
            self.notify_("Le moteur se charge encore, un instant…")
        return self.api is not None

    def notify_(self, text: str, bad: bool = False) -> None:
        self.notify(clean(text, 400), severity="warning" if bad else "information", markup=False)

    @property
    def view(self) -> str:
        return self.query_one("#views", ContentSwitcher).current or "home"

    def case_name(self) -> str:
        return next((c["name"] for c in self.api.cases.list() if c["id"] == self.case_id), "") if self.api else ""

    def paint_bar(self) -> None:
        bar = Text(no_wrap=True, overflow="ellipsis")
        for v, (key, label) in VIEWS.items():
            on_ = v == self.view
            bar.append(f"[{key.upper()}]", "bold reverse" if on_ else "bold").append(f" {label}  ", "bold" if on_ else "")
        if name := self.case_name():
            bar.append(f"│ {clean(name, 40)}", "italic")
        self.query_one("#bar", Static).update(bar)

    def show_home(self) -> None:
        t = Text(f"\n  Enquête en sources ouvertes, locale et sourcée · version {__version__}\n\n")
        for v, about in ABOUT.items():
            key, label = VIEWS[v]
            t.append(f"  [{key.upper()}]", "bold").append(f"  {label:<16}").append(f"{about}\n", "dim")
        t.append("\n  [T]", "bold").append("  change la couleur    ").append("[Q]", "bold").append("  quitte    ")
        t.append("[Échap]", "bold").append("  quitte la zone de texte pour utiliser les lettres\n")
        cs, unread = self.api.cases.list(), self.api.watches.unread()
        t.append(f"\n  {self.api.store.count()} éléments indexés · {len(cs)} dossier(s) · {unread} alerte(s) non lue(s)\n", "dim")
        t.append("  Les recherches sur la vie privée d'une personne sont refusées. Vous êtes responsable de l'usage que vous en faites.\n", "dim")
        self.query_one("#welcome", Static).update(t)
        self.paint_bar()

    def check_action(self, action: str, parameters) -> bool | None:
        return self.view in self.ONLY[action] if action in self.ONLY and self.is_mounted else True

    async def action_go(self, view: str) -> None:
        if not self.ready():
            return
        self.query_one("#views", ContentSwitcher).current = view
        self.set_focus(None)
        if view == "home":
            self.show_home()
        elif view == "cases":
            self.show_cases()
        elif view == "sources":
            t = self.query_one("#source-list", DataTable)
            t.clear()
            for s in await self.api.sources():
                t.add_row(Text(clean(s["label"])), RELIABILITY.get(s["reliability"], ""), "oui" if s["requires_key"] else "", Text(clean(s["license"], 60)))
        elif view == "log":
            t = self.query_one("#audit", DataTable)
            t.clear()
            for e in self.api.store.audit_log(200):
                t.add_row(e["ts"][:16].replace("T", " "), e["action"], Text(clean(e["query"], 70)), str(e["result_count"]), e["outcome"])
        focus = {"search": "#results" if self.items else "#q", "cases": "#case-list", "chat": "#ask-ai", "domain": "#d",
                 "sources": "#source-list", "log": "#audit"}.get(view)
        if focus:
            self.query_one(focus).focus()
        self.paint_bar()
        self.refresh_bindings()

    def action_type(self) -> None:
        self.query_one({"search": "#q", "chat": "#ask-ai", "domain": "#d"}[self.view]).focus()

    def action_leave(self) -> None:
        if isinstance(self.screen, Ask):
            self.screen.action_close()
        else:
            self.query_one({"search": "#results", "cases": "#case-list", "chat": "#answer", "domain": "#facts"}.get(self.view, "#views")).focus()

    def action_tint(self) -> None:
        names = [t.name for t in THEMES]
        self.theme = names[(names.index(self.theme) + 1) % len(names)]
        if self.api:
            self.api.store.set_setting("tui_theme", self.theme)

    # --- messages du moteur ---
    async def on_engine(self, method: str, params: dict) -> None:
        if params.get("stream_id") not in self.jobs.values():
            return
        if method == "search.partial":
            self.arrived[params["source"]] = "!" if params["error"] else str(len(params["items"]))
            self.paint_sources()
        elif method == "chat.progress":
            steps = params["steps"]
            tail = f"{steps[-1]['tool']} « {clean(steps[-1]['query'], 60)} »" if steps else ""
            self.query_one("#working", Static).update(Text(f"⠿ {params['phase']}…  {len(steps)} étape(s)  {tail}   [K] arrêter"))
        elif method == "explore.progress":
            self.query_one("#found", Static).update(Text(f"⠿ {clean(params['message'], 160)}   [K] arrêter"))

    def paint_sources(self) -> None:
        t = Text("⠿ Recherche…  ")
        for name, n in self.arrived.items():
            t.append(f"{name} {n}  ", "red" if n == "!" else "")
        self.query_one("#found", Static).update(t)

    async def action_stop(self) -> None:
        if await self.api.cancel(self.jobs.get(self.view, "")):
            self.notify_("Arrêté.")

    # --- recherche ---
    @on(Input.Submitted, "#q")
    def _search(self, e: Input.Submitted) -> None:
        if self.ready() and e.value.strip():
            self.run_search(e.value.strip())

    @work(exclusive=True, group="search")
    async def run_search(self, query: str) -> None:
        self.arrived = {}
        self.jobs["search"] = job = uuid.uuid4().hex
        self.paint_sources()
        try:
            r = await self.api.search(query, stream_id=job)
        except Exception as x:  # noqa: BLE001
            self.query_one("#found", Static).update(Text(f"Erreur : {clean(x)}"))
            return
        table = self.query_one("#results", DataTable)
        table.clear()
        self.items = r["items"]
        self.query_one("#detail", Static).update("")
        if r["refused"]:
            self.query_one("#found", Static).update(Text(f"Hors périmètre. {r['refused']['reason']} Alternative : {r['refused']['alternative']}"))
            return
        for i in self.items:
            table.add_row(CODES.get(i["entity_type"], "?"), Text(clean(i["title"], 90)), i["source"], (i["date"] or "")[:10])
        down = f" · sans réponse : {', '.join(r['errors'])}" if r["errors"] else ""
        self.query_one("#found", Static).update(Text(f"{len(self.items)} résultat(s) pour « {clean(query, 80)} »{down}"))
        if self.items and self.view == "search":
            table.focus()

    @on(DataTable.RowHighlighted, "#results")
    def _detail(self, e: DataTable.RowHighlighted) -> None:
        if not 0 <= e.cursor_row < len(self.items):
            return
        i = self.items[e.cursor_row]
        t = Text(clean(i["title"], 200) + "\n", "bold")
        t.append(f"{clean(i['snippet'], 400)}\n", "not bold")
        t.append(f"{TYPE_LABELS.get(i['entity_type'], '')} · {i['source']} · {RELIABILITY.get(i['reliability'], '')} · collecté le {i['collected_at'][:10]}\n{clean(i['url'], 300)}", "dim not bold")
        self.query_one("#detail", Static).update(t)

    def current(self) -> dict | None:
        row = self.query_one("#results", DataTable).cursor_row
        return self.items[row] if 0 <= row < len(self.items) else None

    @on(DataTable.RowSelected, "#results")
    def action_open(self) -> None:
        i = self.current()
        if i and is_web(i["url"]):
            open_url(i["url"])
            self.notify_("Ouvert dans le navigateur.")

    async def action_keep(self) -> None:
        i = self.current()
        if not i:
            return
        if not self.case_name():
            self.use_case((await self.api.case_create("Nouvelle enquête"))["id"])
        await self.api.case_add_item(self.case_id, i)
        self.notify_(f"Ajouté à « {self.case_name()} ».")

    def action_explore(self) -> None:
        q = self.query_one("#q", Input).value.strip()
        if q and self.ready():
            self.run_explore(q)
        else:
            self.notify_("Écrivez d'abord un sujet dans la zone de recherche.")

    @work(exclusive=True, group="search")
    async def run_explore(self, question: str) -> None:
        self.jobs["search"] = job = uuid.uuid4().hex
        found = self.query_one("#found", Static)
        found.update(Text("⠿ Exploration : la carte se construit seule…   [K] arrêter"))
        try:
            out = await self.api.explore(question, stream_id=job)
        except Exception as x:  # noqa: BLE001
            found.update(Text(f"Erreur : {clean(x)}"))
            return
        if out.get("cancelled"):
            found.update("Exploration arrêtée. Les étapes terminées sont dans vos dossiers.")
        elif out.get("refused"):
            found.update(Text(f"Hors périmètre. {out['refused']['reason']} Alternative : {out['refused']['alternative']}"))
        else:
            self.use_case(out["case"]["id"])
            found.update(Text(f"Exploration terminée : {len(out['case']['nodes'])} entités. [D] pour ouvrir le dossier."))

    # --- dossiers ---
    def use_case(self, cid: str) -> None:
        self.case_id = cid
        self.api.store.set_setting("tui_case", cid)
        self.paint_bar()

    def show_cases(self, at: str | None = None) -> None:
        t = self.query_one("#case-list", DataTable)
        t.clear()
        self.rows = self.api.cases.list()
        for c in self.rows:
            t.add_row("●" if c["id"] == self.case_id else "", Text(clean(c["name"], 60)), str(c["nodes"]), c["updated_at"][:10])
        self.query_one("#case-info", Static).update("Entrée : dossier actif (reçoit les résultats) · C créer · E exporter · Suppr corbeille · U remettre")
        want = at or self.case_id
        row = next((k for k, c in enumerate(self.rows) if c["id"] == want), 0)
        if self.rows:
            t.move_cursor(row=row)
            self.show_tree(self.rows[row]["id"])
        else:
            self.query_one("#tree", Tree).reset(Text("Aucun dossier : C pour en créer un"))

    def selected_case(self) -> str | None:
        row = self.query_one("#case-list", DataTable).cursor_row
        return self.rows[row]["id"] if 0 <= row < len(self.rows) else None

    @on(DataTable.RowHighlighted, "#case-list")
    def _peek(self, e: DataTable.RowHighlighted) -> None:
        if 0 <= e.cursor_row < len(self.rows):
            self.show_tree(self.rows[e.cursor_row]["id"])

    @on(DataTable.RowSelected, "#case-list")
    def _activate(self) -> None:
        if cid := self.selected_case():
            self.use_case(cid)
            self.show_cases(cid)

    def show_tree(self, cid: str) -> None:
        c = self.api.cases.get(cid)
        tree = self.query_one("#tree", Tree)
        tree.reset(Text(clean(c["name"], 80), "bold"))
        names, groups = {n["id"]: clean(n["label"], 60) for n in c["nodes"]}, {}
        for n in c["nodes"]:
            groups.setdefault(n["type"], []).append(n)
        most = max((len(g) for g in groups.values()), default=1)
        for kind, ns in sorted(groups.items(), key=lambda g: -len(g[1])):
            size = max(1, round(12 * len(ns) / most))
            branch = tree.root.add(Text(f"{TYPE_LABELS.get(kind, kind):<16} {'█' * size} {len(ns)}"), expand=len(ns) <= 8)
            for n in ns[:200]:
                ties = [(e.get("label") or "lié à", names[e["target"]], "→") for e in c["edges"] if e["source"] == n["id"] and e["target"] in names]
                ties += [(e.get("label") or "lié à", names[e["source"]], "←") for e in c["edges"] if e["target"] == n["id"] and e["source"] in names]
                leaf = branch.add(Text(names[n["id"]]), allow_expand=bool(ties))
                for label, other, arrow in ties[:40]:
                    leaf.add_leaf(Text(f"{arrow} {clean(label, 40)} {arrow} {other}", "dim"))
        tree.root.expand()

    @work(group="ask")
    async def action_new_case(self) -> None:
        name = await self.push_screen_wait(Ask("Nom du nouveau dossier", "Nouvelle enquête"))
        if name:
            self.use_case((await self.api.case_create(name))["id"])
            self.show_cases()

    async def action_export(self) -> None:
        if cid := self.selected_case():
            self.notify_(f"Rapport enregistré : {await self.api.case_export(cid, 'html')}")

    async def action_trash(self) -> None:
        if cid := self.selected_case():
            await self.api.case_trash([cid])
            self.trashed.append(cid)
            if cid == self.case_id:
                self.case_id = None
            self.show_cases()
            self.paint_bar()
            self.notify_(f"Mis à la corbeille ({TRASH_DAYS} jours). U pour le remettre.")

    async def action_restore(self) -> None:
        old = self.trashed.pop() if self.trashed else next((c["id"] for c in self.api.cases.list(trash=True)), None)
        if not old:
            return self.notify_("La corbeille est vide.")
        await self.api.case_restore([old])
        self.show_cases(old)
        self.notify_("Dossier remis en place.")

    # --- assistant ---
    def action_deep(self) -> None:
        self.deep = not self.deep
        self.query_one("#working", Static).update("Mode approfondi : plus d'étapes, plus long." if self.deep else "Mode rapide.")

    @on(Input.Submitted, "#ask-ai")
    def _question(self, e: Input.Submitted) -> None:
        if self.ready() and e.value.strip():
            self.run_chat(e.value.strip())
            e.input.value = ""

    @work(exclusive=True, group="chat")
    async def run_chat(self, question: str) -> None:
        log, working = self.query_one("#answer", RichLog), self.query_one("#working", Static)
        log.write(Text(f"\n› {clean(question)}", "bold"))
        self.jobs["chat"] = job = uuid.uuid4().hex
        working.update("⠿ Réfléchit…   [K] arrêter")
        self.query_one("#answer").focus()
        ask = [*self.history, {"role": "user", "content": question}]
        try:
            out = await self.api.chat(ask, self.case_id if self.case_name() else None, job, self.deep)
        except Exception as x:  # noqa: BLE001
            working.update("")
            log.write(Text(f"Erreur : {clean(x)}"))
            return
        working.update("")
        if out.get("cancelled"):
            log.write(Text("Réponse arrêtée.", "dim"))
            return
        self.history = [*ask, {"role": "assistant", "content": out["reply"]}][-12:]
        urls = {r["url"] for r in (out.get("refs") or {}).values() if is_web(r.get("url"))}
        log.write(Text(safe_reply(out["reply"], urls)))
        if out.get("map_ignored"):
            log.write(Text(f"  Dossier « {clean(out['map_ignored'], 60)} » non utilisé : la question porte sur un autre sujet.", "dim"))
        if out.get("provider"):
            log.write(Text(f"  {len(out['steps'])} étape(s) · {out['provider']} · à vérifier dans les sources", "dim"))

    # --- nom de domaine ---
    @on(Input.Submitted, "#d")
    def _domain(self, e: Input.Submitted) -> None:
        if self.ready() and e.value.strip():
            self.run_domain(e.value.strip())

    @work(exclusive=True, group="domain")
    async def run_domain(self, domain: str) -> None:
        log = self.query_one("#facts", RichLog)
        log.clear()
        log.write("⠿ Consultation des registres publics…")
        r, h, m = await asyncio.gather(self.api.tool_rdap(domain), self.api.live("host", target=domain),
                                       self.api.live("mail_security", domain=domain), return_exceptions=True)
        log.clear()

        def part(title: str, got, lines) -> None:
            log.write(Text(f"── {title} " + "─" * max(0, 60 - len(title)), "bold"))
            if isinstance(got, BaseException):
                log.write(Text(f"  indisponible : {clean(got, 200)}", "dim"))
                return
            for a, b in lines(got):
                if b:
                    log.write(Text(f"  {clean(a, 20):<16}").append(clean(b, 600)))
            log.write("")
        def ports(ps: list) -> str:
            more = f" et {len(ps) - 14} autres (souvent un réseau de protection comme Cloudflare)" if len(ps) > 14 else ""
            return (", ".join(map(str, ps[:14])) or "aucun connu") + more
        part("Enregistrement (RDAP)", r, lambda r: [
            ("créé le", r.get("registered")), ("expire le", r.get("expires")), ("serveurs", ", ".join(r.get("nameservers", []))),
            *[(", ".join(e["roles"]), e["name"]) for e in r.get("entities", [])]] if r["found"] else [("", "Domaine non trouvé dans le registre.")])
        part("Exposition publique (aucun scan)", h, lambda h: [
            *[(k, ", ".join(v[:4])) for k, v in h["dns"].items() if k != "TXT"],
            *[(x["ip"], f"ports {ports(x.get('ports', []))}" + (f" · failles possibles : {len(x['vulns'])}" if x.get("vulns") else "")) for x in h["hosts"]]])
        part("Protection des e-mails", m, lambda m: [(i["check"], f"{'✓' if i['state'] == 'bon' else '✗'} {i['value']}") for i in m["items"]])
        log.scroll_home(animate=False)
        log.focus()


def run() -> None:
    OsintHub().run()
