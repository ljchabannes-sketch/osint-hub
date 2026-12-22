import json

import respx

from osint_hub import ai
from osint_hub.cases import Cases
from osint_hub.connectors import registry
from osint_hub.explore import explore
from osint_hub.search import Engine
from osint_hub.store import Store

from .test_cases import CHILD
from .test_core import mock_all


class FakeAI(ai.Provider):
    name = "fake"

    def __init__(self):
        self.calls = []

    async def complete(self, system, prompt, schema=None):
        self.calls.append(prompt)
        if schema:  # garde tout sauf le dernier candidat, explore le premier
            n = prompt.count("\n") - 2
            return json.dumps({"decisions": [{"i": i, "keep": i < max(n, 1), "expand": i == 0} for i in range(max(n, 1))]})
        return "Airbus SE est une organisation [1]."


@respx.mock
async def test_explore_builds_map_with_rules(monkeypatch):
    mock_all(respx)
    respx.get(url__regex=r".*/lei-records/[^/]+/direct-children").respond(json=CHILD)
    respx.get(url__regex=r".*/(direct|ultimate)-parent").respond(404)

    async def no_ai(*a, **k):
        return None
    monkeypatch.setattr(ai, "get_provider", no_ai)
    store = Store(":memory:")
    events = []

    async def progress(p):
        events.append(p)
    out = await explore(Engine(store, registry()), Cases(store), "airbus", depth=1, progress=progress, read_web=False)
    c = out["case"]
    labels = {n["label"] for n in c["nodes"]}
    assert {"airbus", "AIRBUS SE", "AIRBUS SAS"} <= labels  # racine, résultat, filiale trouvée par pivot
    assert any(e["label"] == "filiale de" for e in c["edges"])
    assert events[-1]["message"] == "Exploration terminée." and c["summary"] is None
    assert store.audit_log()[0]["action"] == "explore"


@respx.mock
async def test_explore_uses_ai_triage_and_synthesis(monkeypatch):
    mock_all(respx)
    respx.get(url__regex=r".*/lei-records/[^/]+/direct-children").respond(json=CHILD)
    respx.get(url__regex=r".*/(direct|ultimate)-parent").respond(404)
    fake = FakeAI()

    async def get(*a, **k):
        return fake
    monkeypatch.setattr(ai, "get_provider", get)
    store = Store(":memory:")
    out = await explore(Engine(store, registry()), Cases(store), "airbus", depth=1, read_web=False)
    assert "[1]" in out["case"]["summary"] and "Références" in out["case"]["summary"]
    assert out["ai"] == "fake" and len(fake.calls) >= 2


async def test_explore_refuses_out_of_scope():
    store = Store(":memory:")
    out = await explore(Engine(store, {}), Cases(store), "adresse personnelle de Jean Dupont")
    assert out["refused"] and Cases(store).list() == []
