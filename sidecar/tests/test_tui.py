import pytest
from textual.widgets import DataTable, Input, Static, Tree

from osint_hub.models import Item
from osint_hub.rpc import Api
from osint_hub.store import Store
from osint_hub.tui import OsintHub, clean, safe_reply


@pytest.fixture
def api(monkeypatch):
    a = Api(Store(":memory:"))
    items = [Item(source="gleif", source_id="1", title="Alpha [red]SE[/red]\x1b]0;piège\x07", url="https://example.org/1", entity_type="organization"),
             Item(source="ted", source_id="2", title="Marché", url="javascript:alert(1)", entity_type="contract")]

    async def search(query, filters=None, live=True, stream_id=None):
        if "piraté" in query:
            return {"items": [], "errors": {}, "refused": {"reason": "Fuite de données.", "alternative": "Cherchez l'organisation."}}
        await a.notify("search.partial", {"stream_id": stream_id, "source": "gleif", "items": [1], "error": None})
        return {"items": [i.to_dict() for i in items], "errors": {"gdelt": "délai"}, "refused": None}
    monkeypatch.setattr(a, "search", search)
    return a


def test_text_cannot_drive_the_terminal():
    assert clean("a\x1b[31mb\u202ec\nd") == "a[31mbc d"
    out = safe_reply("Voir https://ok.org/a et https://mal.org/?q=secret ou www.mal.org/x.\nFin [R1]", {"https://ok.org/a"})
    assert "https://ok.org/a" in out and "mal.org" not in out and out.endswith("\nFin [R1]")


async def test_search_keep_and_case_lifecycle(api):
    app = OsintHub(api)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        await pilot.press("r")
        await pilot.press(*"airbus", "enter")  # « r », « a », « s » s'écrivent : ce ne sont pas des raccourcis ici
        await pilot.pause(0.2)
        assert app.query_one("#q", Input).value == "airbus" and app.query_one("#results", DataTable).row_count == 2
        assert "gdelt" in str(app.query_one("#found", Static).render())
        assert "[red]" in str(app.query_one("#detail", Static).render()) and "\x1b" not in str(app.query_one("#detail", Static).render())
        await pilot.press("m", "down", "m")
        await pilot.pause()
        [c] = api.cases.list()
        assert c["nodes"] == 2 and app.case_id == c["id"]
        await pilot.press("d")
        await pilot.pause()
        assert len(app.query_one("#tree", Tree).root.children) == 2
        await pilot.press("delete")
        await pilot.pause()
        assert api.cases.list() == [] and app.case_id is None
        await pilot.press("u")
        await pilot.pause()
        assert len(api.cases.list()) == 1
        await pilot.press("c")
        await pilot.pause()
        app.screen.query_one(Input).value = "Second"
        await pilot.press("enter")
        await pilot.pause()
        assert {x["name"] for x in api.cases.list()} == {"Nouvelle enquête", "Second"}


async def test_only_web_links_open(api, monkeypatch):
    opened = []
    monkeypatch.setattr("osint_hub.tui.open_url", opened.append)
    app = OsintHub(api)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.press("r", "x", "enter")
        await pilot.pause(0.2)
        await pilot.press("v", "down", "v")
        await pilot.pause()
        assert opened == ["https://example.org/1"]


async def test_refusal_chat_and_every_view(api, monkeypatch):
    async def chat(messages, case_id=None, stream_id=None, deep=False):
        await api.notify("chat.progress", {"stream_id": stream_id, "steps": [], "phase": "Réfléchit", "thought": "", "draft": ""})
        return {"reply": f"Réponse {len(messages)} http://mal.org/x", "refs": {}, "steps": [], "provider": "essai", "map_ignored": None}
    monkeypatch.setattr(api, "chat", chat)
    app = OsintHub(api)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.press("r")
        app.query_one("#q", Input).value = "mot de passe piraté"
        await pilot.press("enter")
        await pilot.pause(0.2)
        assert "Hors périmètre" in str(app.query_one("#found", Static).render())
        await pilot.press("escape", "a", *"oui", "enter")
        await pilot.pause(0.2)
        lines = " ".join(s.text for s in app.query_one("#answer").lines)
        assert "Réponse 1" in lines and "mal.org" not in lines and len(app.history) == 2
        for key, view in (("s", "sources"), ("j", "log"), ("n", "domain")):
            await pilot.press("escape", key)
            await pilot.pause()
            assert app.view == view
        assert app.query_one("#source-list", DataTable).row_count > 15
        await pilot.press("escape", "h", "t")
        assert app.view == "home" and app.theme == "ambre" and api.store.get_setting("tui_theme", "") == "ambre"


def test_unverified_address_glued_to_other_characters_is_removed():
    ok = {"https://ok.org/a"}
    for before in ("_", "1", "é", "__", "(", "=", "x", "«"):
        for url in ("https://mal.org/?q=s", "HTTPS://mal.org/x", "www.mal.org/x", "mailto:a@mal.org", "www2.mal.org/?q=s", "ftp.mal.org/x", "a@mal.org",
                    "mal.org/?q=s", "mal.org?q=s", "mal.org:8080/x", "mal.org./x", "a.mal.org#s", "https://ok.org/a|https://mal.org/x"):
            assert "mal.org" not in safe_reply(f"Voir {before}{url} fin", ok), before + url
    assert safe_reply("_https://ok.org/a.", ok) == "_https://ok.org/a."
    for text in ("airbus.com est actif, voir airbus.com.", "Airbus S.A./N.V. et/ou 45.60.99.0/24", "robots.txt ? oui", "ok.org/a", "v1.2/3 à 10:30"):
        assert safe_reply(text, ok) == text  # le texte ordinaire et les sources vérifiées restent intacts
