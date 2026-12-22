import base64
import io

import respx

from osint_hub import tools


def test_sun_noon_paris_summer():
    r = tools.sun(48.85, 2.35, "2024-06-21T12:00:00+00:00", 10)
    assert 60 < r["elevation"] < 66 and 170 < r["azimuth"] < 200 and 4 < r["shadow_length_m"] < 7
    assert tools.sun(48.85, 2.35, "2024-06-21T00:00:00+00:00")["daylight"] is False


def test_exif_rounds_gps():
    from PIL import Image
    img = Image.new("RGB", (4, 4))
    ex = img.getexif()
    ex[0x010F] = "Canon"
    gps = ex.get_ifd(0x8825)
    gps.update({1: "N", 2: (48.0, 51.0, 30.0), 3: "E", 4: (2.0, 21.0, 7.0)})
    buf = io.BytesIO()
    img.save(buf, "JPEG", exif=ex)
    out = tools.exif(base64.b64encode(buf.getvalue()).decode())
    assert out["tags"]["Make"] == "Canon" and out["gps"]["lat"] == 48.9 and out["gps"]["lon"] == 2.4


@respx.mock
async def test_rdap_keeps_organisations_only():
    respx.get("https://rdap.org/domain/example.com").respond(json={
        "status": ["active"], "events": [{"eventAction": "registration", "eventDate": "1995-08-14T04:00:00Z"}],
        "nameservers": [{"ldhName": "A.IANA-SERVERS.NET"}],
        "entities": [{"roles": ["registrar"], "vcardArray": ["vcard", [["fn", {}, "text", "RESERVED-IANA"]]]},
                     {"roles": ["registrant"], "vcardArray": ["vcard", [["fn", {}, "text", "Jean Dupont"], ["kind", {}, "text", "individual"]]]}]})
    r = await tools.rdap("www.example.com")
    assert r["registered"] == "1995-08-14" and r["nameservers"] == ["a.iana-servers.net"]
    assert [e["name"] for e in r["entities"]] == ["RESERVED-IANA"]


def test_crowd_and_dorks():
    assert tools.crowd(length_m=100, width_m=20)["estimates"]["dense"] == 4000
    d = tools.dorks("Dassault Aviation", "dassault-aviation.com")
    assert any(x["query"] == "site:dassault-aviation.com filetype:pdf" for x in d)
    try:
        tools.dorks("adresse personnelle de Jean Dupont")
        assert False
    except ValueError:
        pass
