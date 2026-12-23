import json

import respx

from osint_hub import ai
from osint_hub.cases import node_from_item
from osint_hub.connectors import registry
from osint_hub.links import candidates, discover, norm_name
from osint_hub.models import Item
from osint_hub.rpc import Api
from osint_hub.store import Store
from osint_hub.watch import Watches

from .test_core import mock_all

ORG = node_from_item(Item(source="gleif", source_id="L1", title="DASSAULT AVIATION SA", url="u1", entity_type="organization"))
TED = node_from_item(Item(source="ted", source_id="T1", title="France-Paris : maintenance Rafale", url="u2",
                          entity_type="contract", snippet="Avis T1 · attributaire : Dassault Aviation"))
OTHER = node_from_item(Item(source="gdelt", source_id="G1", title="Météo à Lyon", url="u3", entity_type="event"))


class ScriptedAI(ai.Provider):
    name = "scripted"

    def __init__(self, answers):
        self.answers = list(answers)
        self.prompts = []

    async def complete(self, system, prompt, schema=None):
        self.prompts.append(prompt)
        return json.dumps(self.answers.pop(0))


# --- liens ---
def test_norm_name_drops_legal_forms():
    assert norm_name("DASSAULT AVIATION SA") == norm_name("Dassault Aviation") == "dassault aviation"


def test_candidates_find_name_cited_in_contract():
    c = candidates([ORG, TED, OTHER], [])
    assert len(c) == 1 and {c[0][0]["id"], c[0][1]["id"]} == {ORG["id"], TED["id"]}
    assert candidates([ORG, TED], [{"source": ORG["id"], "target": TED["id"]}]) == []  # déjà relié


async def test_discover_with_ai_keeps_only_valid_confident_links():
    fake = ScriptedAI([{"links": [{"i": 0, "valid": True, "relation": "attributaire de", "confidence": 0.9,
                                   "reason": "cité comme attributaire"}]}])
    [e] = await discover([ORG, TED, OTHER], [], fake)
    assert e["label"] == "attributaire de" and e["origin"] == "suggested" and "90%" in e["note"]
    fake = ScriptedAI([{"links": [{"i": 0, "valid": True, "relation": "x", "confidence": 0.2, "reason": "vague"}]}])
    assert await discover([ORG, TED], [], fake) == []


async def test_discover_without_ai_uses_rules():
    [e] = await discover([ORG, TED], [], None)
    assert "non vérifié" in e["note"]


# --- surveillance ---
async def test_watch_runs_and_alerts_on_change():
    w = Watches(Store(":memory:"))
    wid = w.add("Airbus", interval_hours=24)["id"]
    w.db.execute("UPDATE watches SET next_run='2000-01-01T00:00:00+00:00'")
    assert [x["id"] for x in w.due()] == [wid]

    async def explore_fn(q, **kw):
        return {"refused": None, "case": {"id": "c2", "diff": {"new": ["AIRBUS SAS"], "gone": []}}}
    alert = await w.run(wid, explore_fn)
    assert alert["n_new"] == 1 and alert["new_labels"] == ["AIRBUS SAS"] and w.unread() == 1
    assert w.due() == [] and w.get(wid)["case_id"] == "c2"
    w.mark_read()
    assert w.unread() == 0


async def test_watch_error_is_kept_and_retried_later():
    w = Watches(Store(":memory:"))
    wid = w.add("Airbus")["id"]

    async def boom(q, **kw):
        raise RuntimeError("source en panne")
    assert await w.run(wid, boom) is None
    assert "panne" in w.get(wid)["last_error"]


async def test_watch_add_refuses_out_of_scope():
    api = Api(Store(":memory:"), {})
    try:
        await api.watch_add("adresse personnelle de Jean Dupont")
        assert False
    except ValueError:
        pass


# --- chat ---
@respx.mock
async def test_chat_searches_then_answers_with_suggestion(monkeypatch):
    mock_all(respx)
    fake = ScriptedAI([
        {"reply": "", "actions": [{"tool": "search", "query": "Airbus", "ref": ""}], "suggestions": []},
        {"reply": "Airbus SE a un LEI [R1].", "actions": [],
         "suggestions": [{"type": "add_to_map", "label": "Ajouter Airbus SE", "query": "", "ref": "R1"},
                         {"type": "add_to_map", "label": "inexistant", "query": "", "ref": "R99"}]},
    ])

    async def get(*a, **k):
        return fake
    monkeypatch.setattr(ai, "get_provider", get)
    api = Api(Store(":memory:"), registry())
    c = await api.case_create("Groupe Airbus")
    out = await api.chat([{"role": "user", "content": "Que sait-on d'Airbus ?"}], c["id"])
    assert out["reply"].startswith("Airbus SE") and out["steps"][0]["tool"] == "search"
    assert len(out["suggestions"]) == 1 and out["suggestions"][0]["item"]["uid"]
    assert "[R1]" in fake.prompts[1] and "Carte ouverte" in fake.prompts[0]


async def test_chat_refuses_private_person_without_calling_ai(monkeypatch):
    async def get(*a, **k):
        raise AssertionError("l'IA ne doit pas être appelée")
    monkeypatch.setattr(ai, "get_provider", get)
    out = await Api(Store(":memory:"), {}).chat([{"role": "user", "content": "adresse personnelle de Jean Dupont"}])
    assert out["reply"].startswith("Je ne peux pas")


# --- lecture web ---
@respx.mock
async def test_web_reader_respects_robots_and_finds_links():
    from osint_hub.links import discover
    from osint_hub.web import WebReader
    respx.get("https://dassault-aviation.com/robots.txt").respond(text="User-agent: *\nDisallow: /prive\n")
    respx.get("https://dassault-aviation.com/").respond(
        html='<title>Dassault</title><p>Partenaire de Thales SA.</p><a href="https://safran-group.com/x">S</a>',
        headers={"content-type": "text/html"})
    r = WebReader()
    assert await r.fetch("https://dassault-aviation.com/prive/x") is None  # interdit par robots.txt
    dom = node_from_item(Item(source="crtsh", source_id="d", title="dassault-aviation.com", url="u",
                              entity_type="domain"))
    thales = node_from_item(Item(source="gleif", source_id="TH", title="THALES SA", url="u9",
                                 entity_type="organization"))
    [e] = await discover([dom, thales], [], None, reader=r)
    assert e["label"] == "mentionne" and e["evidence_url"].startswith("https://dassault-aviation.com/")
    page = await r.fetch("https://dassault-aviation.com/")
    assert "safran-group.com" in page["domains"]
