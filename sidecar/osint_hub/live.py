"""Outils « situation en temps réel », inspirés du projet ARGUS : événements et infrastructures.

Sources ouvertes, en lecture seule : USGS (séismes), NASA FIRMS (feux, clé gratuite), adsb.lol (trafic aérien
ADS-B public), Digitraffic (navires AIS, Finlande/Baltique), CelesTrak (satellites), Shodan InternetDB et
Google DNS (exposition d'une IP ou d'un domaine), Wikipédia (lieux documentés autour d'un point).

Exclu : WiGLE (réseaux Wi-Fi autour d'une adresse, trop proche de la vie privée).
"""
from __future__ import annotations

import csv
import io
import ipaddress
import math
import os
from datetime import datetime, timezone

import httpx

from .connectors.base import USER_AGENT
from .connectors.sources import CrtSh


def _client(timeout: float = 20) -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=timeout, follow_redirects=True, headers={"User-Agent": USER_AGENT})


def _check_coords(lat: float, lon: float) -> None:
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError("Coordonnées invalides.")


async def quakes(min_mag: str = "4.5", period: str = "day") -> dict:
    mag = {"1.0": "1.0", "2.5": "2.5", "4.5": "4.5", "majeurs": "significant"}.get(min_mag, "4.5")
    per = period if period in ("hour", "day", "week", "month") else "day"
    async with _client() as c:
        r = await c.get(f"https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/{mag}_{per}.geojson")
        r.raise_for_status()
    out = []
    for f in r.json().get("features", []):
        p, (lon, lat, depth) = f["properties"], f["geometry"]["coordinates"]
        out.append({"mag": p.get("mag"), "place": p.get("place"), "lat": lat, "lon": lon, "depth_km": depth,
                    "time": datetime.fromtimestamp(p["time"] / 1000, timezone.utc).isoformat(timespec="minutes"),
                    "tsunami": bool(p.get("tsunami")), "alert": p.get("alert"), "url": p.get("url")})
    return {"items": sorted(out, key=lambda q: -(q["mag"] or 0)), "source": "USGS (domaine public)"}


async def fires(lat: float, lon: float, radius_km: float = 50, days: int = 1) -> dict:
    from .secrets import get_secret
    _check_coords(lat, lon)
    key = get_secret("firms") or os.environ.get("FIRMS_MAP_KEY")
    if not key:
        raise PermissionError("Clé NASA FIRMS absente (gratuite sur firms.modaps.eosdis.nasa.gov/api/map_key).")
    d = min(max(radius_km, 5), 300) / 111
    box = f"{lon - d:.3f},{lat - d:.3f},{lon + d:.3f},{lat + d:.3f}"
    async with _client(40) as c:
        r = await c.get(f"https://firms.modaps.eosdis.nasa.gov/api/area/csv/{key}/VIIRS_SNPP_NRT/{box}/{min(max(days, 1), 5)}")
        r.raise_for_status()
    rows = list(csv.DictReader(io.StringIO(r.text)))
    items = [{"lat": float(x["latitude"]), "lon": float(x["longitude"]), "date": f"{x['acq_date']} {x['acq_time']}",
              "confidence": x.get("confidence"), "frp_mw": x.get("frp"), "daynight": x.get("daynight")} for x in rows]
    return {"items": items, "source": "NASA FIRMS (VIIRS)"}


def _ac(a: dict) -> dict:
    return {"callsign": (a.get("flight") or "").strip(), "registration": a.get("r"), "type": a.get("t"),
            "alt_ft": a.get("alt_baro"), "speed_kt": a.get("gs"), "track": a.get("track"), "squawk": a.get("squawk"),
            "emergency": a.get("emergency") if a.get("emergency") not in (None, "none") else None,
            "military": bool((a.get("dbFlags") or 0) & 1), "lat": a.get("lat"), "lon": a.get("lon"),
            "url": f"https://globe.adsb.lol/?icao={a.get('hex')}"}


async def aircraft(mode: str = "area", lat: float = 48.85, lon: float = 2.35, radius_nm: float = 25) -> dict:
    """mode : area (autour d'un point), military (appareils militaires), emergency (squawks 7500/7600/7700)."""
    async with _client() as c:
        if mode == "military":
            ac = (await c.get("https://api.adsb.lol/v2/mil")).json().get("ac", [])
        elif mode == "emergency":
            ac = []
            for sq in ("7500", "7600", "7700"):
                ac += (await c.get(f"https://api.adsb.lol/v2/sqk/{sq}")).json().get("ac", [])
        else:
            _check_coords(lat, lon)
            r = await c.get(f"https://api.adsb.lol/v2/lat/{lat}/lon/{lon}/dist/{min(max(radius_nm, 1), 250):.0f}")
            ac = r.json().get("ac", [])
    items = [_ac(a) for a in ac if a.get("lat") is not None]
    return {"items": items[:500], "count": len(items), "source": "adsb.lol (ADS-B public, ODbL)",
            "note": "7500 : détournement · 7600 : panne radio · 7700 : urgence générale"}


async def ships(lat: float = 60.16, lon: float = 24.95, radius_km: float = 20) -> dict:
    _check_coords(lat, lon)
    async with _client() as c:
        r = await c.get("https://meri.digitraffic.fi/api/ais/v1/locations",
                        params={"latitude": lat, "longitude": lon, "radius": min(max(radius_km, 1), 100)},
                        headers={"Accept-Encoding": "gzip"})
        r.raise_for_status()
        feats = r.json().get("features", [])
        names = {}
        if feats:
            v = await c.get("https://meri.digitraffic.fi/api/ais/v1/vessels", headers={"Accept-Encoding": "gzip"})
            if v.status_code == 200:
                names = {x["mmsi"]: x for x in v.json()}
    items = []
    for f in feats[:300]:
        p, (lo, la) = f["properties"], f["geometry"]["coordinates"]
        meta = names.get(f.get("mmsi") or p.get("mmsi"), {})
        items.append({"mmsi": f.get("mmsi") or p.get("mmsi"), "name": meta.get("name"), "destination": meta.get("destination"),
                      "ship_type": meta.get("shipType"), "speed_kn": p.get("sog"), "course": p.get("cog"),
                      "lat": la, "lon": lo})
    return {"items": items, "source": "Digitraffic (Finlande, CC BY 4.0) — couverture Baltique"}


SAT_GROUPS = {"stations": "Stations spatiales", "weather": "Météo", "gnss": "Navigation (GNSS)",
              "starlink": "Starlink", "military": "Militaires (publics)", "science": "Science",
              "resource": "Observation de la Terre", "geo": "Géostationnaires", "last-30-days": "Lancés (30 j)"}


async def satellites(group: str = "stations", search: str = "") -> dict:
    if group not in SAT_GROUPS:
        raise ValueError("Groupe inconnu.")
    async with _client(30) as c:
        r = await c.get("https://celestrak.org/NORAD/elements/gp.php", params={"GROUP": group, "FORMAT": "json"})
        r.raise_for_status()
    out = []
    for s in r.json():
        if search and search.lower() not in s["OBJECT_NAME"].lower():
            continue
        mm = s.get("MEAN_MOTION") or 0
        period = 1440 / mm if mm else None
        a = (398600.4418 * (period * 60 / (2 * math.pi)) ** 2) ** (1 / 3) if period else None
        out.append({"name": s["OBJECT_NAME"], "norad": s["NORAD_CAT_ID"], "intl": s.get("OBJECT_ID"),
                    "inclination": round(s.get("INCLINATION", 0), 1), "period_min": round(period, 1) if period else None,
                    "altitude_km": round(a - 6371) if a else None, "epoch": s.get("EPOCH", "")[:16],
                    "url": f"https://celestrak.org/satcat/table-satcat.php?CATNR={s['NORAD_CAT_ID']}"})
    return {"items": out[:500], "count": len(out), "source": "CelesTrak"}


async def host(target: str) -> dict:
    """Exposition publique d'une IP ou d'un domaine : DNS, ports et services déjà indexés (aucun scan)."""
    t = target.strip().lower().removeprefix("http://").removeprefix("https://").split("/")[0]
    async with _client() as c:
        ips: list[str] = []
        dns: dict[str, list[str]] = {}
        try:
            ip = ipaddress.ip_address(t)
            if ip.is_private or ip.is_loopback:
                raise ValueError("Adresse privée : rien de public à consulter.")
            ips = [t]
        except ValueError as e:
            if "privée" in str(e):
                raise
            if not CrtSh.looks_like_domain(t):
                raise ValueError("IP ou nom de domaine invalide.") from None
            for typ in ("A", "AAAA", "MX", "NS", "TXT"):
                r = await c.get("https://dns.google/resolve", params={"name": t, "type": typ})
                dns[typ] = [a["data"] for a in r.json().get("Answer", []) if a.get("type") in (1, 28, 15, 2, 16)]
            ips = dns.get("A", [])[:5]
        hosts = []
        for ip in ips:
            r = await c.get(f"https://internetdb.shodan.io/{ip}")
            hosts.append(r.json() | {"ip": ip} if r.status_code == 200 else {"ip": ip, "ports": [], "note": "non indexée"})
    return {"target": t, "dns": dns, "hosts": hosts,
            "source": "Google DNS · Shodan InternetDB (données déjà publiques, aucun scan lancé)"}


async def wiki_near(lat: float, lon: float, radius_m: int = 2000, lang: str = "fr") -> dict:
    _check_coords(lat, lon)
    lang = lang if lang in ("fr", "en", "de", "es", "it") else "fr"
    async with _client() as c:
        r = await c.get(f"https://{lang}.wikipedia.org/w/api.php",
                        params={"action": "query", "list": "geosearch", "gscoord": f"{lat}|{lon}",
                                "gsradius": min(max(radius_m, 10), 10000), "gslimit": 50, "format": "json"})
        r.raise_for_status()
    return {"items": [{"title": g["title"], "dist_m": round(g["dist"]), "lat": g["lat"], "lon": g["lon"],
                       "url": f"https://{lang}.wikipedia.org/?curid={g['pageid']}"}
                      for g in r.json().get("query", {}).get("geosearch", [])],
            "source": f"Wikipédia ({lang}), CC BY-SA"}
