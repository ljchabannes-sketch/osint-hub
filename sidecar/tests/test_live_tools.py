import pytest
import respx

from osint_hub import live


@respx.mock
async def test_quakes_sorted_by_magnitude():
    respx.get(url__startswith="https://earthquake.usgs.gov").respond(json={"features": [
        {"properties": {"mag": 4.6, "place": "A", "time": 0}, "geometry": {"coordinates": [1, 2, 10]}},
        {"properties": {"mag": 6.1, "place": "B", "time": 0, "tsunami": 1}, "geometry": {"coordinates": [3, 4, 20]}}]})
    r = await live.quakes()
    assert [q["place"] for q in r["items"]] == ["B", "A"] and r["items"][0]["tsunami"]


@respx.mock
async def test_emergency_squawks_merged():
    respx.get(url__regex=r"https://api.adsb.lol/v2/sqk/7700").respond(json={"ac": [
        {"hex": "a", "flight": "AFR1 ", "squawk": "7700", "emergency": "general", "lat": 1, "lon": 2}]})
    respx.get(url__regex=r"https://api.adsb.lol/v2/sqk/75|76").respond(json={"ac": []})
    r = await live.aircraft("emergency")
    assert r["count"] == 1 and r["items"][0]["callsign"] == "AFR1" and r["items"][0]["emergency"] == "general"


@respx.mock
async def test_host_domain_dns_and_internetdb():
    respx.get(url__startswith="https://dns.google/resolve").respond(json={"Answer": [{"type": 1, "data": "1.2.3.4"}]})
    respx.get("https://internetdb.shodan.io/1.2.3.4").respond(json={"ip": "1.2.3.4", "ports": [443], "vulns": []})
    r = await live.host("https://example.com/x")
    assert r["dns"]["A"] == ["1.2.3.4"] and r["hosts"][0]["ports"] == [443]


async def test_host_rejects_private_ip():
    with pytest.raises(ValueError):
        await live.host("192.168.1.10")


async def test_fires_needs_key(monkeypatch):
    monkeypatch.setattr("osint_hub.secrets.get_secret", lambda n: None)
    monkeypatch.delenv("FIRMS_MAP_KEY", raising=False)
    with pytest.raises(PermissionError):
        await live.fires(48.8, 2.3)
