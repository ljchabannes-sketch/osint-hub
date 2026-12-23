"""Sources de la phase 3 et outils associés (réseau simulé)."""
import json

import pytest
import respx

from osint_hub import live
from osint_hub.connectors import registry
from osint_hub.connectors.open_data import Associations, Bodacc, ClinicalTrials, Nvd, UsaSpending, Wikidata
from osint_hub.pivots import available
from osint_hub.policy import check_query

PM = json.dumps({"personne": {"typePersonne": "pm", "denomination": "AIRBUS"}})
PP = json.dumps({"personne": {"typePersonne": "pp", "nom": "DUPONT"}})


def _notice(i, persons):
    return {"id": i, "familleavis_lib": "Procédures collectives", "commercant": "X", "registre": ["383 474 814", "383474814"],
            "listepersonnes": persons, "dateparution": "2026-01-01", "tribunal": "Toulouse"}


def test_bodacc_drops_natural_persons():
    assert Bodacc.to_item(_notice("A1", PP)) is None
    assert Bodacc.to_item(_notice("A2", None)) is None  # dans le doute, écarté
    assert Bodacc.to_item(_notice("A3", json.dumps({"personne": [json.loads(PM)["personne"], json.loads(PP)["personne"]]}))) is None
    it = Bodacc.to_item(_notice("A4", PM))
    assert "SIREN 383474814 " in it.snippet and it.entity_type == "document"


def test_association_never_shows_street_address():
    it = Associations.to_item({"id": 1, "titre": "CLUB.", "numero_rna": "W123456789", "typeavis": "Création",
                               "commune_actuelle": "Antibes", "adresse_actuelle": "12 chemin privé"})
    assert "Antibes" in it.snippet and "chemin" not in it.snippet and "RNA W123456789" in it.snippet


def _claim(v):
    return [{"rank": "normal", "mainsnak": {"datavalue": {"value": v}}}]


@respx.mock
async def test_wikidata_bridges_ids_and_drops_people():
    respx.get(url__regex=r".*wbsearchentities.*").respond(json={"search": [{"id": "Q1"}, {"id": "Q2"}]})
    respx.get(url__regex=r".*wbgetentities.*").respond(json={"entities": {
        "Q1": {"id": "Q1", "labels": {"fr": {"value": "Airbus"}}, "descriptions": {}, "claims": {
            "P31": _claim({"id": "Q783794"}), "P1616": _claim("383474814"), "P1278": _claim("529900FCMZ4LKXFD0R69")}},
        "Q2": {"id": "Q2", "labels": {"fr": {"value": "Une personne"}}, "claims": {"P31": _claim({"id": "Q5"})}}}})
    [it] = await Wikidata().search_live("Airbus")
    assert it.entity_type == "organization" and "SIREN 383474814" in it.snippet and "LEI 529900FCMZ4LKXFD0R69" in it.snippet


@respx.mock
async def test_text_sources_ignore_domain_queries():
    for name in ("wikidata", "bodacc", "associations", "ror", "cordis", "usaspending", "worldbank", "fedregister",
                 "clinicaltrials", "datagouv", "crossref", "nvd"):
        assert await registry()[name].search_live("airbus.com") == []  # aucun appel réseau : respx échouerait


@respx.mock
async def test_nvd_reads_most_recent_page():
    route = respx.get(url__startswith=Nvd.URL)
    route.side_effect = lambda req: __import__("httpx").Response(200, json={"totalResults": 50, "vulnerabilities": [
        {"cve": {"id": "CVE-2026-1", "published": "2026-01-01T", "descriptions": [{"lang": "en", "value": "old"}]}},
        {"cve": {"id": "CVE-2026-2", "published": "2026-02-01T", "descriptions": [{"lang": "en", "value": "new"}]}}]})
    items = await Nvd().search_live("fortinet", limit=5)
    assert route.calls[-1].request.url.params["startIndex"] == "45" and items[0].source_id == "CVE-2026-2"


def test_us_contract_and_trial_without_people():
    it = UsaSpending.to_item({"generated_internal_id": "G", "Award ID": "W5", "Recipient Name": "AIRBUS", "Award Amount": 1500000.0,
                              "Awarding Agency": "DoD", "Description": "HELICOPTER"})
    assert "attributaire : AIRBUS" in it.snippet and "1 500 000 USD" in it.snippet
    t = ClinicalTrials.to_item({"protocolSection": {"identificationModule": {"nctId": "NCT1", "briefTitle": "T"},
                                                    "sponsorCollaboratorsModule": {"leadSponsor": {"name": "Dr Jean", "class": "INDIV"}}}})
    assert "Jean" not in t.snippet


def test_cve_is_not_mistaken_for_a_phone_number():
    assert check_query("CVE-2021-44228").allowed
    assert not check_query("06 12 34 56 78").allowed


def test_new_pivots_need_exact_siren():
    ids = {p["id"] for p in available({"type": "organization", "source": "wikidata", "label": "X", "snippet": "SIREN 383474814"})}
    assert {"bodacc_notices", "wikidata_owners", "wikidata_children"} <= ids and "wikidata_match" not in ids
    assert "bodacc_notices" not in {p["id"] for p in available({"type": "organization", "source": "gleif", "label": "X"})}


@respx.mock
async def test_mail_security_flags_weak_domain_and_hides_report_address():
    def answer(req):
        import httpx
        name, typ = req.url.params["name"], req.url.params["type"]
        data = {("a.com", "TXT"): (16, '"v=spf1 +all"'), ("_dmarc.a.com", "TXT"): (16, '"v=DMARC1; p=none; rua=mailto:jean@a.com"')}.get((name, typ))
        return httpx.Response(200, json={"Answer": [{"type": data[0], "data": data[1]}] if data else []})
    respx.get(url__startswith="https://dns.google/resolve").mock(side_effect=answer)
    r = await live.mail_security("a.com")
    st = {x["check"]: x["state"] for x in r["items"]}
    assert st["SPF"] == st["DMARC"] == st["DNSSEC"] == "à renforcer" and "jean@" not in json.dumps(r)


async def test_tools_reject_bad_input():
    for job in (live.network("192.168.1.1"), live.network("abc"), live.mail_security("pas un domaine"), live.weather_past(1, 1, "hier")):
        with pytest.raises(ValueError):
            await job


@respx.mock
async def test_exploited_filters_and_survives_missing_epss(monkeypatch):
    monkeypatch.setattr(live, "_KEV", {"at": 0.0, "rows": []})
    base = {"product": "FortiWeb", "vulnerabilityName": "n", "dateAdded": "2026-01-01", "knownRansomwareCampaignUse": "Known"}
    respx.get(url__startswith="https://www.cisa.gov").respond(json={"vulnerabilities": [
        {**base, "cveID": "CVE-1", "vendorProject": "Fortinet"}, {**base, "cveID": "CVE-2", "vendorProject": "Autre", "product": "Z"}]})
    respx.get(url__startswith="https://api.first.org").respond(503)
    r = await live.exploited("fortinet")
    assert [x["cve"] for x in r["items"]] == ["CVE-1"] and r["items"][0]["ransomware"] and r["items"][0]["epss"] is None
