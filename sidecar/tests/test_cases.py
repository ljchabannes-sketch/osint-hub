import respx

from osint_hub.cases import Cases, node_from_item
from osint_hub.connectors import registry
from osint_hub.models import Item
from osint_hub.pivots import available, run_pivot
from osint_hub.rpc import Api
from osint_hub.store import Store

from .test_core import GLEIF

ORG = Item(source="gleif", source_id="R0MUWSFPU8MPRO8K5P83", title="AIRBUS SE", url="https://search.gleif.org/x",
           entity_type="organization")
CHILD = {"data": [{"attributes": {"lei": "CHILD1", "entity": {"legalName": {"name": "AIRBUS SAS"},
         "legalAddress": {"city": "Blagnac", "country": "FR"}, "status": "ACTIVE"}}}]}


def test_case_crud_and_markdown():
    cases = Cases(Store(":memory:"))
    c = cases.create("Enquête Airbus")
    a = node_from_item(ORG)
    a["note"] = "Société holding"
    b = node_from_item(Item(source="ted", source_id="1-2026", title="Maintenance", url="https://ted/1", entity_type="contract"))
    edge = {"id": "e1", "source": a["id"], "target": b["id"], "label": "attributaire de", "origin": "manual",
            "evidence_url": "https://ted/1"}
    orphan = {"id": "e2", "source": a["id"], "target": "absent", "label": "x"}
    c = cases.save(c["id"], [a, b], [edge, orphan])
    assert len(c["edges"]) == 1  # lien orphelin retiré
    md = cases.to_markdown(c["id"])
    assert "# Enquête Airbus" in md and "Société holding" in md and "attributaire de" in md
    assert "1. https://search.gleif.org/x" in md
    assert cases.list()[0]["nodes"] == 2
    cases.delete(c["id"])
    assert cases.list() == []


def test_available_pivots_depend_on_type():
    org = {p["id"] for p in available(node_from_item(ORG))}
    assert {"gleif_parents", "gleif_children", "ted_contracts"} <= org and "crt_subdomains" not in org
    dom = {p["id"] for p in available({"type": "domain", "label": "example.org"})}
    assert dom == {"crt_subdomains", "gdelt_news", "wayback"}


@respx.mock
async def test_pivot_children_links_child_to_parent():
    respx.get("https://api.gleif.org/api/v1/lei-records/R0MUWSFPU8MPRO8K5P83/direct-children").respond(json=CHILD)
    store = Store(":memory:")
    out = await run_pivot(store, registry(), node_from_item(ORG), "gleif_children")
    [n] = out["nodes"]
    [e] = out["edges"]
    assert n["label"] == "AIRBUS SAS" and e["source"] == n["id"] and e["target"] == "gleif:R0MUWSFPU8MPRO8K5P83"
    assert e["label"] == "filiale de" and store.audit_log()[0]["action"] == "pivot"


@respx.mock
async def test_pivot_parent_404_means_no_parent():
    respx.get(url__regex=r".*/(direct|ultimate)-parent").respond(404)
    out = await run_pivot(Store(":memory:"), registry(), node_from_item(ORG), "gleif_parents")
    assert out["nodes"] == []


async def test_pivot_respects_policy():
    node = {"id": "x", "type": "organization", "label": "contact@exemple.fr", "source": "manual"}
    out = await run_pivot(Store(":memory:"), registry(), node, "ted_contracts")
    assert out["refused"] and out["nodes"] == []


async def test_rpc_add_item_dedupes():
    api = Api(Store(":memory:"), registry())
    c = await api.case_create("t")
    for _ in range(2):
        c = await api.case_add_item(c["id"], ORG.to_dict())
    assert len(c["nodes"]) == 1


@respx.mock
async def test_pivot_match_is_marked_suggested():
    respx.get("https://api.gleif.org/api/v1/lei-records").respond(json=GLEIF)
    node = node_from_item(Item(source="ted", source_id="9", title="Airbus", url="u", entity_type="organization"))
    out = await run_pivot(Store(":memory:"), registry(), node, "gleif_match")
    assert out["edges"][0]["origin"] == "suggested"
