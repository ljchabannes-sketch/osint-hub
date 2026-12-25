import httpx
import respx

from osint_hub.connectors.more import Sirene
from osint_hub.connectors.people import Hatvp, PublicFigures
from osint_hub.pivots import available
from osint_hub.policy import check_query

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
