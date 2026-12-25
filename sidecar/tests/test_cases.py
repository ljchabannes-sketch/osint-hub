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


def test_trash_restore_and_purge():
    from osint_hub.watch import Watches
    store = Store(":memory:")
    cases, watches = Cases(store), Watches(store)
    a, b, c = (cases.create(n)["id"] for n in ("A", "B", "C"))
    w = watches.add("sujet", case_id=a)
    store.db.execute("INSERT INTO alerts(watch_id, ts, case_id, question, n_new, n_gone, new_labels, gone_labels) "
                     "VALUES (1, '2026', ?, 'q', 1, 0, '[]', '[]')", (a,))
    store.db.execute("INSERT INTO memory(ts, kind, question, norm, case_id, result_uids, summary) "
                     "VALUES ('2026', 'explore', 'q', 'q', ?, '[]', 'synthèse')", (a,))
    cases.pin(c)
    assert cases.list()[0]["id"] == c and cases.list()[0]["pinned"]
    cases.trash([a, b, "inconnu"])
    assert [x["id"] for x in cases.list()] == [c] and {x["id"] for x in cases.list(trash=True)} == {a, b}
    assert cases.in_trash(a) and cases.empty_trash(30) == 0  # trop récent pour l'effacement automatique
    cases.restore([b])
    assert {x["id"] for x in cases.list()} == {b, c}
    assert cases.empty_trash() == 1 and cases.list(trash=True) == []
    assert watches.alerts() == [] and watches.get(w["id"])["case_id"] is None
    assert store.db.execute("SELECT COUNT(*) FROM memory").fetchone()[0] == 0


def test_old_trash_is_emptied_and_old_versions_still_write():
    store = Store(":memory:")
    cases = Cases(store)
    a = cases.create("A")["id"]
    cases.trash([a])
    store.db.execute("UPDATE case_meta SET deleted_at='2020-01-01T00:00:00+00:00'")
    assert cases.empty_trash(30) == 1
    store.db.execute("INSERT INTO cases VALUES ('x','Ancienne version','2026','2026','{\"nodes\": [], \"edges\": []}')")
    assert cases.list()[0]["name"] == "Ancienne version"


def test_rename_duplicate_and_merge():
    cases = Cases(Store(":memory:"))
    n1, n2 = node_from_item(ORG), {**node_from_item(ORG), "id": "x2", "label": "Autre"}
    e = {"id": "e", "source": n1["id"], "target": "x2", "label": "lié à"}
    a = cases.create("A")["id"]
    cases.save(a, [n1, n2], [e], summary="S")
    cases.rename(a, " Neuf ")
    d = cases.duplicate(a)
    assert d["name"] == "Neuf (copie)" and len(d["nodes"]) == 2 and d["summary"] == "S" and d["id"] != a
    b = cases.create("B")["id"]
    cases.save(b, [n1], [])
    m = cases.merge(b, [n1, n2], [e])
    assert len(m["nodes"]) == 2 and len(m["edges"]) == 1 and m["nodes"][1]["y"] > m["nodes"][0]["y"]
    assert len(cases.merge(b, [n1, n2], [e])["nodes"]) == 2
