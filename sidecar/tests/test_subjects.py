import pytest

from osint_hub.store import Store
from osint_hub.subjects import Subjects, changes, subject_of


def test_meme_sujet_quelle_que_soit_la_formulation():
    assert subject_of("c'est quoi le site airbus.com ?") == ("airbus.com", "domain")
    assert subject_of("Est-ce que https://www.airbus.com/fr est en ligne") == ("airbus.com", "domain")
    assert subject_of("Parle-moi de Dassault Aviation")[0] == subject_of("infos sur dassault aviation")[0]


def test_changements_domaine():
    old = {"resolves": True, "ips": ["1.1.1.1"], "ports": [80, 443], "http": "page lue"}
    new = {"resolves": True, "ips": ["2.2.2.2"], "ports": [443], "http": "page lue"}
    d = changes(old, new, "domain")
    assert any("+ 2.2.2.2" in c and "- 1.1.1.1" in c for c in d)
    assert any("ports" in c and "- 80" in c for c in d)
    assert changes(old, old, "domain") == []


@pytest.mark.asyncio
async def test_suivi_sujet_topic(tmp_path):
    s = Subjects(Store(str(tmp_path / "t.db")))
    a = await s.track("parle moi de dassault aviation", "dossier A", ["x", "y"])
    assert not a["known"] and a["times_seen"] == 1
    b = await s.track("infos sur Dassault Aviation ?", "dossier B", ["y", "z"])
    assert b["known"] and b["times_seen"] == 2 and len(b["phrasings"]) == 2
    assert b["context_changed"] and b["previous_context"] == "dossier A"
    assert "1 résultat(s) nouveau(x)" in b["changes"] and "1 résultat(s) disparu(s)" in b["changes"]


async def test_hors_ligne_aucun_reseau_et_oubli(tmp_path):
    store = Store(str(tmp_path / "t.db"))
    s = Subjects(store)
    a = await s.track("airbus.com est en ligne ?", live=False)  # aucun appel réseau possible ici
    assert not a["checked"] and a["changes"] == []
    await s.track("parle moi de airbus.com")
    s.forget_question("airbus.com est en ligne ?")
    assert [p["q"] for p in s.get("airbus.com")["phrasings"]] == ["parle moi de airbus.com"]
    s.forget_question("parle moi de airbus.com")
    assert s.get("airbus.com") is None


async def test_retention(tmp_path):
    store = Store(str(tmp_path / "t.db"))
    s = Subjects(store)
    await s.track("parle moi de dassault aviation", result_uids=["x"])
    store.db.execute("UPDATE subjects SET last_seen='2000-01-01T00:00:00+00:00'")
    store.db.commit()
    store.apply_retention()
    assert s.get(subject_of_key := "dassault aviation") is None, subject_of_key
