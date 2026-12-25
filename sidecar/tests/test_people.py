import asyncio

import httpx
import pytest
import respx

from osint_hub.connectors.more import Sirene
from osint_hub.connectors.people import Hatvp, PublicFigures
from osint_hub.pivots import available
from osint_hub.policy import check_query


@pytest.fixture(autouse=True)
def own_data(tmp_path, monkeypatch):
    monkeypatch.setattr(Hatvp, "cache", staticmethod(lambda: tmp_path / "hatvp.csv"))


CSV = """civilite;prenom;nom;classement;type_mandat;qualite;type_document;departement;date_publication;date_depot;nom_fichier;url_dossier;open_data;statut_publication;id_origine;url_photo
Mme;Anne;MARTÉL;x;depute;Députée du Nord;di;59;2026-01-02;2025-01-01;f;/pages_nominatives/martel-anne;;Livrée;1;https://photo.example/a.jpg
Mme;Anne;MARTÉL;x;commune;Maire de Lille;di;59;2024-01-02;2023-01-01;f;/pages_nominatives/martel-anne;;Livrée;1;
M.;Paul;DURAND;y;commune;Maire de Lens;di;62;;2025-01-01;;/pages_nominatives/durand-paul;;En cours;;
"""


@respx.mock
async def test_hatvp_groups_offices_without_photo():
    route = respx.get(Hatvp.URL).mock(return_value=httpx.Response(200, content=CSV.encode()))
    c = Hatvp()
    [it] = await c.search_live("anne martel")
    assert it.title == "Anne MARTÉL" and it.entity_type == "person" and "Députée du Nord · Maire de Lille" in it.snippet
    assert "photo" not in str(it.to_dict())
    assert [i.title for i in await c.search_live("maire lens")] == ["Paul DURAND"]
    assert await c.search_live("Jean Inconnu") == [] and route.call_count == 1  # liste lue une seule fois


def _id(q, **qual):
    return {"mainsnak": {"datavalue": {"value": {"id": q}}}, "rank": "normal",
            "qualifiers": {k: [{"datavalue": {"value": {"time": f"+{v}-00-00T00:00:00Z"}}}] for k, v in qual.items()}}


@respx.mock
async def test_only_people_with_an_office_and_nothing_private():
    respx.get(url__regex=r".*wbsearchentities.*").respond(json={"search": [{"id": "Q1"}, {"id": "Q2"}]})
    lab = lambda t: {"fr": {"value": t}}
    ents = {"Q1": {"id": "Q1", "labels": lab("Ministre X"), "descriptions": lab("née à Lyon, épouse de Y"), "claims": {
                "P31": [_id("Q5")], "P39": [_id("Q9", P580=2020, P582=2022)], "P26": [_id("Q77")], "P551": [_id("Q78")]}},
            "Q2": {"id": "Q2", "labels": lab("Particulier"), "claims": {"P31": [_id("Q5")]}},
            "Q9": {"id": "Q9", "labels": lab("ministre")}}
    respx.get(url__regex=r".*wbgetentities.*").respond(json={"entities": ents})
    [it] = await PublicFigures().search_live("X")
    assert it.title == "Ministre X" and it.snippet == "ministre (2020-2022)"


@respx.mock
async def test_mandates_skip_family_assets_and_namesakes():
    d = lambda nom, q: [{"type_dirigeant": "personne physique", "prenoms": "PAUL", "nom": nom, "qualite": q}]
    rows = [("1", "5800", d("DURAND", "Administrateur")), ("2", "6540", d("DURAND", "Gérant")), ("3", "5710", d("DUPONT", "Président")),
            ("4", "5710", d("DURAND", "Associé")), ("5", "1000", d("DURAND", None))]
    respx.get(url__startswith=Sirene.URL).respond(json={"results": [
        {"siren": s, "nom_complet": f"S{s}", "nature_juridique": n, "etat_administratif": "A", "dirigeants": ds} for s, n, ds in rows]})
    assert [i.source_id for i in await Sirene().led_by("Paul Durand")] == ["1"]
    assert await Sirene().led_by("Durand") == []  # un nom seul ne suffit pas


def test_pivot_and_private_life_refused():
    node = {"id": "hatvp:x", "type": "person", "source": "hatvp", "label": "Paul Durand"}
    assert "person_mandates" in {p["id"] for p in available(node)}
    assert "person_mandates" not in {p["id"] for p in available({**node, "source": "manual"})}
    for q in ("épouse de Paul Durand", "vie privée de Paul Durand", "où habite Paul Durand", "lieu de travail de Paul Durand"):
        assert not check_query(q).allowed, q
    assert check_query("Paul Durand maire de Lens").allowed and check_query("Femme Actuelle").allowed


def _str(v, rank="normal", **qual):
    return {"mainsnak": {"datavalue": {"value": v}}, "rank": rank, "qualifiers": {k: [{}] for k in qual}}


@respx.mock
async def test_accounts_only_for_public_figures_and_exact_name():
    respx.get(url__regex=r".*wbsearchentities.*").respond(json={"search": [{"id": "Q1"}, {"id": "Q2"}]})
    lab = lambda t: {"fr": {"value": t}}
    nets = {"P2002": [_str("ancien", P582=1), _str("elue_x"), _str("../evil")], "P4033": [_str("elue@social.example")]}
    ents = {"Q1": {"id": "Q1", "labels": lab("Élue Martin"), "claims": {"P31": [_id("Q5")], "P39": [_id("Q9")], **nets}},
            "Q2": {"id": "Q2", "labels": lab("Élue Martin"), "claims": {"P31": [_id("Q5")], "P2002": [_str("particulier")]}},
            "Q9": {"id": "Q9", "labels": lab("maire")}}
    respx.get(url__regex=r".*wbgetentities.*").respond(json={"entities": ents})
    items = await PublicFigures().search_live("elue martin")
    assert [i.url for i in items if i.entity_type == "account"] == ["https://x.com/elue_x", "https://social.example/@elue"]
    assert not [i for i in await PublicFigures().search_live("martin") if i.entity_type == "account"]


def test_named_person_comes_first_and_first_name_only_is_dropped():
    from osint_hub.models import Item
    from osint_hub.search import lexical_rerank
    mk = lambda t, k, s: Item(source="s", source_id=t, title=t, url="u", entity_type=k, score=s)
    rows = [mk("Donald Institute", "organization", .9), mk("Livre sur Donald Trump", "document", .8),
            mk("Donald Trump · X : @a", "account", .1), mk("Donald Trump", "person", .05)]
    assert [i.entity_type for i in lexical_rerank("donald trump", rows)] == ["person", "account", "document"]
    assert len(lexical_rerank("donald", rows)) == 4


def test_sirene_survives_missing_first_name():
    it = Sirene.to_item({"siren": "1", "nom_complet": "S", "nature_juridique": "5710", "etat_administratif": "A",
                         "dirigeants": [{"type_dirigeant": "personne physique", "prenoms": None, "nom": "DURAND", "qualite": None}]})
    assert "Durand (dirigeant)" in it.snippet


@respx.mock
async def test_overloaded_wikidata_is_retried_then_reported(monkeypatch):
    from osint_hub.connectors import open_data

    async def nap(_):
        pass
    monkeypatch.setattr(open_data.asyncio, "sleep", nap)
    busy = httpx.Response(200, json={"error": {"code": "cirrussearch-too-busy-error"}})
    route = respx.get(url__regex=r".*wbsearchentities.*").mock(side_effect=[busy, httpx.Response(200, json={"search": []})])
    assert await PublicFigures().search_live("Paul Durand") == [] and route.call_count == 2
    route.mock(side_effect=[busy] * 3)
    with pytest.raises(RuntimeError, match="surchargé"):
        await PublicFigures().search_live("Paul Durand")


@respx.mock
async def test_declarations_only_when_published_online():
    respx.get(Hatvp.URL).mock(return_value=httpx.Response(200, content=(CSV.replace(";f;", ";martel.pdf;", 1)).encode()))
    [d] = await Hatvp().declarations("martel-anne")
    assert d.url == "https://www.hatvp.fr/livraison/dossiers/martel.pdf" and d.title == "Déclaration d'intérêts : Anne MARTÉL"
    assert await Hatvp().declarations("durand-paul") == []


@respx.mock
async def test_slow_list_keeps_downloading_then_is_kept_on_disk(monkeypatch):
    async def slow(_):
        await asyncio.sleep(0.2)
        return httpx.Response(200, content=CSV.encode())
    route = respx.get(Hatvp.URL).mock(side_effect=slow)
    monkeypatch.setattr(Hatvp, "PATIENCE", 0.01)
    c = Hatvp()
    with pytest.raises(TimeoutError, match="se télécharge"):
        await c.search_live("anne martel")
    await asyncio.sleep(0.4)
    assert len(await c.search_live("anne martel")) == 1
    assert len(await Hatvp().search_live("anne martel")) == 1 and route.call_count == 1  # relancé : lu sur le disque
