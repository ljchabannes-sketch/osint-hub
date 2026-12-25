import json

import httpx
import respx

from osint_hub import ai
from osint_hub.cases import Cases
from osint_hub.connectors import registry
from osint_hub.explore import explore
from osint_hub.search import Engine
from osint_hub.store import Store

from .test_cases import CHILD
from .test_core import GLEIF, mock_all


@respx.mock
async def test_search_remembers_question_and_flags_known_items():
    mock_all(respx)
    eng = Engine(Store(":memory:"), registry())
    first = await eng.search("Airbus")
    assert first.previous == []
    second = await eng.search("airbus ")  # même question, casse et espaces différents
    assert second.previous and second.previous[0]["exact"]
    gleif = next(i for i in second.items if i.source == "gleif")
    assert gleif.seen_before and not next(i for i in first.items if i.source == "gleif").seen_before
    assert [m["question"] for m in eng.memory.recent()] == ["airbus "] or eng.memory.recent()[0]["kind"] == "search"


def test_memory_forget_and_wipe():
    store = Store(":memory:")
    eng = Engine(store, {})
    eng.memory.record("search", "Airbus", [])
    mid = eng.memory.recent()[0]["id"]
    eng.memory.forget(mid)
    assert eng.memory.recent() == []
    eng.memory.record("search", "Thales", [])
    store.wipe()
    assert eng.memory.recent() == []


@respx.mock
async def test_second_exploration_is_compared_with_first(monkeypatch):
    mock_all(respx)
    respx.get(url__regex=r".*/(direct|ultimate)-parent").respond(404)
    children = respx.get(url__regex=r".*/lei-records/[^/]+/direct-children")
    children.respond(json={"data": []})

    async def no_ai(*a, **k):
        return None
    monkeypatch.setattr(ai, "get_provider", no_ai)
    store = Store(":memory:")
    eng, cases = Engine(store, registry()), Cases(store)
    first = (await explore(eng, cases, "airbus", depth=1, read_web=False))["case"]
    assert first.get("diff") is None

    children.respond(json=CHILD)  # une filiale apparaît dans la source
    second = (await explore(eng, cases, "Airbus", depth=1, read_web=False))["case"]
    d = second["diff"]
    assert d["previous_case_id"] == first["id"] and "AIRBUS SAS" in d["new"] and d["kept"] >= 1
    assert next(n for n in second["nodes"] if n["label"] == "AIRBUS SAS")["is_new"]
    assert "Évolution depuis" in cases.to_markdown(second["id"])


async def test_provider_choice_respects_settings(monkeypatch):
    monkeypatch.setattr(ai, "get_secret", lambda name: {"openrouter": "k"}.get(name))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    store = Store(":memory:")
    p = await ai.get_provider(store)
    assert isinstance(p, ai.OpenRouterProvider)
    store.set_setting("ai_provider", "none")
    assert await ai.get_provider(store) is None


@respx.mock
async def test_openrouter_sends_schema_and_key():
    route = respx.post("https://openrouter.ai/api/v1/chat/completions").respond(
        json={"choices": [{"message": {"content": '{"decisions": []}'}}]})
    p = ai.OpenRouterProvider("sk-or-test", "mistralai/mistral-large")
    out = await p.complete_json("s", "p", ai.TRIAGE_SCHEMA)
    req = route.calls[0].request
    body = json.loads(req.content)
    assert out == {"decisions": []} and req.headers["Authorization"] == "Bearer sk-or-test"
    assert body["model"] == "mistralai/mistral-large" and body["response_format"]["type"] == "json_schema"


@respx.mock
async def test_openrouter_catalog_splits_free_and_paid():
    def m(i, pin, pout, created=1, params=("structured_outputs",), out=("text",)):
        return {"id": i, "name": i, "created": created, "context_length": 1000, "supported_parameters": list(params),
                "architecture": {"output_modalities": list(out)}, "pricing": {"prompt": pin, "completion": pout}}
    respx.get("https://openrouter.ai/api/v1/models").respond(json={"data": [
        m("a/old", "0.000002", "0.00001"), m("a/new", "0.000001", "0.000002", 5), m("a/x:free", "0", "0"), m("openrouter/auto", "-1", "-1"),
        m("~a/latest", "0", "0"), m("a/new:batch", "0", "0"), m("a/son", "0", "0", out=("text", "audio")), m("a/sans-schema:free", "0", "0", params=())]})
    got = await ai.OpenRouterProvider.models()
    assert [x["id"] for x in got] == ["a/x:free", "a/new", "a/old", "openrouter/auto"]
    assert [x["free"] for x in got] == [True, False, False, False]
    assert got[2]["in"] == 2 and got[2]["out"] == 10 and got[3]["in"] is None


@respx.mock
async def test_openrouter_rate_limit_is_retried_once_then_explained():
    import pytest
    url = "https://openrouter.ai/api/v1/chat/completions"
    route = respx.post(url)
    route.side_effect = [httpx.Response(429, headers={"retry-after": "0"}), httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})]
    assert await ai.OpenRouterProvider("k", "a/x:free").complete("s", "p") == "ok"
    route.side_effect = [httpx.Response(429, headers={"retry-after": "3600"})]
    with pytest.raises(RuntimeError, match="modèles gratuits"):
        await ai.OpenRouterProvider("k", "a/x:free").complete("s", "p")


async def test_model_arriving_later_replaces_every_vector():
    """Premier lancement : on cherche avant que le modèle soit téléchargé, puis il prend la suite."""
    from osint_hub.models import Item
    from osint_hub.search import Engine
    from osint_hub.store import Store

    class Late:
        name = "tardif"

        def embed(self, texts):
            return [[1.0] + [0.0] * 383 for _ in texts]
    store = Store(":memory:")
    engine = Engine(store, {})
    store.upsert([Item(source="s", source_id="1", title="Alpha", url="u", entity_type="topic")], engine.embedder.embed(["Alpha"]))
    engine.memory.record("search", "alpha", [])
    await engine.adopt(Late())
    assert store.vectors()[0][1][0] == 1.0 and store.get_setting("embedder", "") == "tardif"
    assert engine.memory.similar("autre chose")[0]["similarity"] == 1.0  # la question mémorisée a suivi
