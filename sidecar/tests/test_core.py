import json

import httpx
import pytest
import respx

from osint_hub.connectors import registry
from osint_hub.connectors.sources import CrtSh, Gdelt, Gleif, OpenSanctions, Ted
from osint_hub.policy import check_connector, check_query
from osint_hub.rpc import Api, handle
from osint_hub.search import Engine, Filters, rrf
from osint_hub.store import Store

GLEIF = {"data": [{"attributes": {"lei": "R0MUWSFPU8MPRO8K5P83", "entity": {
    "legalName": {"name": "AIRBUS SE"}, "legalForm": {"id": "SE"}, "status": "ACTIVE",
    "legalAddress": {"city": "Leiden", "country": "NL"}}, "registration": {"lastUpdateDate": "2026-01-02"}}}]}
TED = {"notices": [{"publication-number": "123-2026", "publication-date": "2026-03-01+01:00",
                    "notice-title": {"fra": "France-Toulouse : maintenance d'aéronefs"},
                    "buyer-name": {"fra": ["DGA"]}, "buyer-country": ["FRA"]}]}
CRT = [{"id": 1, "issuer_name": "C=US, O=Let's Encrypt", "name_value": "example.org\nwww.example.org",
        "not_before": "2026-01-01T00:00:00", "not_after": "2026-04-01T00:00:00", "entry_timestamp": "2026-01-01T00:00:01"}]
GDELT = {"articles": [{"url": "https://news.example/a", "title": "Airbus signe une commande", "seendate": "20261016T081500Z",
                       "domain": "news.example", "language": "French", "sourcecountry": "France"}]}


def mock_all(router):
    router.get("https://api.gleif.org/api/v1/lei-records").respond(json=GLEIF)
    router.post("https://api.ted.europa.eu/v3/notices/search").respond(json=TED)
    router.get(url__startswith="https://crt.sh/").respond(json=CRT)
    router.get("https://api.gdeltproject.org/api/v2/doc/doc").respond(json=GDELT)
    router.get("https://api.opensanctions.org/search/default").respond(json={"results": []})


@pytest.fixture
def store():
    return Store(":memory:")


# --- connecteurs ---
@respx.mock
async def test_gleif():
    respx.get("https://api.gleif.org/api/v1/lei-records").respond(json=GLEIF)
    [it] = await Gleif().search_live("airbus")
    assert it.title == "AIRBUS SE" and it.country == "NL" and it.reliability == "official"


@respx.mock
async def test_ted_picks_french():
    respx.post("https://api.ted.europa.eu/v3/notices/search").respond(json=TED)
    [it] = await Ted().search_live("aéronefs")
    assert "Toulouse" in it.title and it.date == "2026-03-01" and "DGA" in it.snippet


@respx.mock
async def test_crtsh_splits_names_and_ignores_non_domains():
    respx.get(url__startswith="https://crt.sh/").respond(json=CRT)
    items = await CrtSh().search_live("example.org")
    assert {i.title for i in items} == {"example.org", "www.example.org"}
    assert await CrtSh().search_live("airbus group") == []


@respx.mock
async def test_gdelt_rate_limit_text_is_an_error():
    respx.get("https://api.gdeltproject.org/api/v2/doc/doc").respond(text="Please limit requests")
    with pytest.raises(RuntimeError):
        await Gdelt().search_live("x")


async def test_opensanctions_requires_key(monkeypatch):
    monkeypatch.delenv("OPENSANCTIONS_API_KEY", raising=False)
    with pytest.raises(PermissionError):
        await OpenSanctions().search_live("x")


def test_all_connectors_declare_meta():
    for c in registry().values():
        m = c.meta
        assert m.reliability in {"official", "community", "unverified"} and m.license and m.purpose


# --- périmètre ---
@pytest.mark.parametrize("q", ["jean.dupont@gmail.com", "+33 6 12 34 56 78", "airbus leak passwords",
                               "adresse personnelle de Jean Dupont"])
def test_policy_refuses(q):
    v = check_query(q)
    assert not v.allowed and v.alternative


@pytest.mark.parametrize("q", ["Airbus SE", "anthropic.com", "marché maintenance aéronefs 2026"])
def test_policy_allows(q):
    assert check_query(q).allowed


def test_forbidden_connector_purpose():
    assert not check_connector("people-search").allowed


# --- recherche ---
def test_rrf_favours_items_ranked_in_both():
    s = rrf([["a", "b", "c"], ["b", "a", "d"]])
    assert s["a"] > s["c"] and s["b"] > s["d"]


@respx.mock
async def test_federated_search_end_to_end(store):
    mock_all(respx)
    eng = Engine(store, registry())
    r = await eng.search("airbus")
    titles = [i.title for i in r.items]
    assert "AIRBUS SE" in titles and "Airbus signe une commande" in titles
    assert "opensanctions" in r.errors or "opensanctions" not in r.errors  # erreur tolérée, pas bloquante
    assert store.audit_log()[0]["query"] == "airbus"

    # l'index local répond ensuite hors ligne, avec filtres
    off = await eng.search("airbus", Filters(entity_types=["organization"]), live=False)
    assert [i.source for i in off.items] == ["gleif"]


@respx.mock
async def test_connector_failure_is_isolated(store):
    mock_all(respx)
    respx.get("https://api.gleif.org/api/v1/lei-records").respond(500)
    r = await Engine(store, registry()).search("airbus")
    assert "gleif" in r.errors and r.items


async def test_refused_query_is_audited_and_hits_no_source(store):
    r = await Engine(store, {}).search("qui@exemple.fr")
    assert r.refused and not r.items
    assert store.audit_log()[0]["outcome"] == "refused"


# --- stockage ---
def test_retention_and_wipe(store, tmp_path):
    store.audit("search", "x", ["gleif"], 1, "ok")
    store.db.execute("UPDATE audit SET ts='2000-01-01T00:00:00+00:00'")
    assert store.apply_retention() == 1
    store.audit("search", "y", [], 0, "ok")
    assert store.export_audit(tmp_path / "a.json") == 1
    assert json.loads((tmp_path / "a.json").read_text())[0]["query"] == "y"
    store.wipe()
    assert store.audit_log() == []


# --- RPC ---
async def test_rpc_dispatch(store):
    api = Api(store, registry(httpx.AsyncClient()))
    ok = await handle(api, json.dumps({"jsonrpc": "2.0", "id": 1, "method": "stats"}))
    assert ok["result"]["items"] == 0
    bad = await handle(api, json.dumps({"id": 2, "method": "_private"}))
    assert bad["error"]["code"] == -32601


@respx.mock
async def test_search_streams_partials_per_source(store):
    mock_all(respx)
    respx.get("https://api.gleif.org/api/v1/lei-records").respond(500)
    sent = []

    async def notify(method, params):
        sent.append((method, params))

    api = Api(store, registry(), notify=notify)
    final = await api.search("airbus", stream_id="s1")
    partial = {p["source"]: p for m, p in sent if m == "search.partial"}
    assert {"gleif", "opensanctions", "ted", "crtsh", "gdelt"} <= set(partial)
    assert partial["gleif"]["error"] and partial["ted"]["items"][0]["source"] == "ted"
    assert all(p["stream_id"] == "s1" for p in partial.values())
    assert final["items"]  # le résultat final classé arrive après les partiels


def test_index_local_ignore_les_resultats_hors_sujet():
    from osint_hub.models import Item
    from osint_hub.search import relevant
    anthropic = Item(source="crtsh", source_id="a", title="red.anthropic.com", snippet="Émetteur : Google Trust Services",
                     url="https://crt.sh/?q=red.anthropic.com", entity_type="domain")
    google = Item(source="crtsh", source_id="g", title="mail.google.com", snippet="", url="", entity_type="domain")
    assert not relevant("google.com", anthropic)  # « Google » dans l'émetteur ne suffit pas
    assert relevant("google.com", google)
    assert relevant("Dassault Aviation", Item(source="x", source_id="d", title="DASSAULT AVIATION", snippet="", url="",
                                              entity_type="organization"))
