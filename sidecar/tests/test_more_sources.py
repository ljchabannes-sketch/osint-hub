import respx

from osint_hub.connectors.more import Boamp, Edgar, Sirene, Wayback
from osint_hub.pivots import available

SIRENE = {"results": [
    {"siren": "712042456", "nom_complet": "DASSAULT AVIATION", "nature_juridique": "5599", "statut_diffusion": "O",
     "etat_administratif": "A", "activite_principale": "30.30Z", "date_creation": "1971-01-01",
     "nombre_etablissements_ouverts": 14, "siege": {"libelle_commune": "PARIS"},
     "dirigeants": [{"nom": "TRAPPIER", "prenoms": "ERIC GERARD", "annee_de_naissance": "1960",
                     "date_de_naissance": "1960-05", "qualite": "Président-directeur général",
                     "type_dirigeant": "personne physique"}]},
    {"siren": "123456789", "nom_complet": "JEAN DUPONT", "nature_juridique": "1000", "statut_diffusion": "O"},
]}
BOAMP = {"results": [{"idweb": "26-1", "objet": "Maintenance Rafale", "nature_libelle": "Avis d'attribution",
                      "nomacheteur": "DGA", "titulaire": "['DASSAULT AVIATION']", "type_marche_facette": "['Services']",
                      "dateparution": "2026-12-01", "url_avis": "https://www.boamp.fr/pages/avis/?q=idweb:26-1"}]}


@respx.mock
async def test_sirene_keeps_function_drops_birth_and_individuals():
    respx.get(url__startswith=Sirene.URL).respond(json=SIRENE)
    items = await Sirene().search_live("dassault")
    assert [i.source_id for i in items] == ["712042456"]  # entrepreneur individuel exclu
    s = items[0].snippet
    assert "Eric Trappier (Président-directeur général)" in s and "1960" not in s


@respx.mock
async def test_boamp_parses_titulaire_and_party_search():
    route = respx.get(url__startswith=Boamp.URL).respond(json=BOAMP)
    [i] = await Boamp().by_party("DASSAULT AVIATION")
    assert "attributaire : DASSAULT AVIATION" in i.snippet and i.entity_type == "contract"
    assert "titulaire+like" in str(route.calls[0].request.url)


@respx.mock
async def test_wayback_one_capture_per_year_domain_only():
    respx.get(url__startswith="https://web.archive.org/cdx").respond(json=[
        ["timestamp", "original", "statuscode"], ["19970122144452", "http://x.com/", "200"],
        ["20240101000000", "http://x.com/", "200"]])
    items = await Wayback().search_live("x.com")
    assert items[0].date == "2024-01-01" and items[0].url.startswith("https://web.archive.org/web/2024")
    assert await Wayback().search_live("Airbus SE") == []


async def test_edgar_needs_contact(monkeypatch):
    monkeypatch.setattr("osint_hub.connectors.more._secret", lambda *a: None)
    try:
        await Edgar().search_live("airbus")
        assert False
    except PermissionError:
        pass


def test_new_pivots_available():
    org = {"type": "organization", "source": "gleif", "country": "FR", "label": "X"}
    ids = {p["id"] for p in available(org)}
    assert {"sirene_match", "boamp_contracts"} <= ids
    assert "wayback" in {p["id"] for p in available({"type": "domain", "label": "x.com"})}
