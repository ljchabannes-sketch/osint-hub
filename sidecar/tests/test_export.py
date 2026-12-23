"""Exports, import d'un dossier tiers, travaux annulables."""
import asyncio
import json
from pathlib import Path

import pytest

from osint_hub import export
from osint_hub.rpc import Api
from osint_hub.store import Store


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("OSINT_HUB_EXPORTS", str(tmp_path))
    return Api(Store(":memory:"), {})


def n(i, **k):
    return {"id": i, "type": "organization", "label": i, "source": "gleif", "source_id": i, "url": "https://x.example/" + i, "snippet": "",
            "date": "2026-01-02", "country": "FR", "reliability": "official", "collected_at": "2026-01-01", "note": "", "x": 0, "y": 0, **k}


async def _case(api):
    c = await api.case_create("Dossier <b>/../x")
    return await api.case_save(c["id"], [n("a", label="<script>alert(1)</script>"), n("b", url="javascript:alert(1)", x=300)],
                               [{"id": "e", "source": "a", "target": "b", "label": "lié", "origin": "suggested", "note": "indice"}])


async def test_html_report_is_escaped_and_marks_unverified(api, tmp_path):
    c = await _case(api)
    p1, p2 = await api.case_export(c["id"], "html"), await api.case_export(c["id"], "html")
    h = Path(p1).read_text()
    assert p1 != p2 and Path(p1).parent == tmp_path  # jamais d'écrasement, jamais hors du dossier
    assert "<script" not in h and "javascript:" not in h and "à vérifier" in h and "<svg" in h and "Chronologie" in h
    assert "(à vérifier)" in await api.case_export_markdown(c["id"])


def test_summary_markup_cannot_inject_html():
    h = export._rich("# Titre <img src=x>\n- **gras** <b onclick=1>\ntexte")
    assert h == '<h3>Titre &lt;img src=x&gt;</h3><p class="li">• <b>gras</b> &lt;b onclick=1&gt;</p><p>texte</p>'


async def test_json_round_trip_and_hostile_import(api):
    c = await _case(api)
    d = json.loads(Path(await api.case_export(c["id"], "json")).read_text())
    back = await api.case_import(json.dumps(d))
    assert back["id"] != c["id"] and len(back["nodes"]) == 2 and back["edges"][0]["origin"] == "suggested"
    assert back["nodes"][1]["url"] == ""  # adresse non http écartée
    d["nodes"][0] |= {"type": ["x"], "x": "NaN", "extra": "y", "label": 5}
    d["edges"].append({"id": "z", "source": "a", "target": "absent"})
    d["edges"][0]["origin"] = {}
    got = export.parse_import(json.dumps(d).replace('"NaN"', "1e999"))
    assert got["nodes"][0]["type"] == "topic" and got["nodes"][0]["x"] == 0 and "extra" not in got["nodes"][0] and len(got["edges"]) == 1
    for bad in ("pas du json", "[]", '{"format":"autre"}', '{"format":"osint-hub-case","nodes":{},"edges":[]}'):
        with pytest.raises(ValueError):
            export.parse_import(bad)


async def test_csv_neutralises_formulas(api):
    t = Path(await api.save_csv("résultats", [["Titre", "Date"], ["=HYPERLINK(1)", None], [" +1", "a;b"]])).read_text(encoding="utf-8-sig")
    assert "'=HYPERLINK(1)" in t and "' +1" in t and '"a;b"' in t
    t = Path(await api.save_csv("x", [["Alpha,=cmd()", 'Beta; "@SUM(1)', "2026-12-23, ok"]])).read_text(encoding="utf-8-sig")
    assert "Alpha,'=cmd()" in t and "Beta;' \"\"@SUM" in t and '"2026-12-23, ok"' in t


async def test_csv_padding_does_not_hide_a_formula(api):
    import csv
    import re
    pads = [p * n for p in (" ", "'", '"', "\n", "\t", " \"", "\u00a0") for n in (1, 7, 8, 9, 20, 21, 50, 5000)]
    cells = [f"{start}{p}=cmd()" for p in pads for start in ("", "Alpha,", "Alpha;", "Alpha\n")]
    path = await api.save_csv("x", [[c] for c in cells])
    with open(path, encoding="utf-8-sig", newline="") as f:
        got = [r[0] for r in csv.reader(f, delimiter=";")]
    assert len(got) == len(cells)
    for v in got:
        assert not any(re.sub(r"""^[\s"]+""", "", x).startswith("=") for x in re.split(r"[,;\t\r\n]", v)), repr(v[:60])


async def test_long_job_can_be_cancelled(api, monkeypatch):
    from osint_hub import ai
    closed = []

    class Slow(ai.Provider):
        name = "lent"

        async def complete(self, *a, **k):
            try:
                await asyncio.sleep(60)
            finally:
                closed.append(1)

    async def get(*a, **k):
        return Slow()
    monkeypatch.setattr(ai, "get_provider", get)
    t = asyncio.create_task(api.chat([{"role": "user", "content": "Airbus"}], stream_id="s1"))
    await asyncio.sleep(0.05)
    assert await api.cancel("s1") and (await t)["cancelled"] and closed == [1]
    assert not await api.cancel("s1") and not api.jobs
