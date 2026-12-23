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


async def disasters(level: str = "orange") -> dict:
    """Catastrophes naturelles en cours ou récentes, avec niveau d'alerte humanitaire (GDACS, ONU et UE)."""
    levels = {"rouge": "Red", "orange": "Orange;Red", "toutes": "Green;Orange;Red"}.get(level, "Orange;Red")
    async with _client(30) as c:
        r = await c.get("https://www.gdacs.org/gdacsapi/api/events/geteventlist/SEARCH",
                        params={"eventlist": "EQ;TC;FL;VO;DR;WF", "alertlevel": levels})
        r.raise_for_status()
    kinds = {"EQ": "Séisme", "TC": "Cyclone", "FL": "Inondation", "VO": "Volcan", "DR": "Sécheresse", "WF": "Feu"}
    items = []
    for f in r.json().get("features", []):
        p, xy = f["properties"], (f.get("geometry") or {}).get("coordinates") or [None, None]
        items.append({"kind": kinds.get(p.get("eventtype"), p.get("eventtype")), "name": p.get("name"), "level": p.get("alertlevel"),
                      "country": p.get("country"), "from": (p.get("fromdate") or "")[:10], "to": (p.get("todate") or "")[:10],
                      "severity": (p.get("severitydata") or {}).get("severitytext"), "lat": xy[1], "lon": xy[0],
                      "url": (p.get("url") or {}).get("report")})
    return {"items": sorted(items, key=lambda x: x["to"], reverse=True), "source": "GDACS (Commission européenne, ONU)"}


async def natural_events(category: str = "") -> dict:
    """Événements naturels ouverts suivis par satellite (NASA EONET)."""
    params = {"status": "open", "limit": 200}
    if category in ("wildfires", "severeStorms", "volcanoes", "floods", "seaLakeIce", "dustHaze", "landslides"):
        params["category"] = category
    async with _client(30) as c:
        r = await c.get("https://eonet.gsfc.nasa.gov/api/v3/events", params=params)
        r.raise_for_status()
    items = []
    for e in r.json().get("events", []):
        g = next((g for g in reversed(e.get("geometry") or []) if g.get("type") == "Point"), None)
        items.append({"title": e["title"], "category": ", ".join(k["title"] for k in e.get("categories", [])),
                      "date": (g or {}).get("date", "")[:16], "lat": g["coordinates"][1] if g else None,
                      "lon": g["coordinates"][0] if g else None,
                      "url": next((s["url"] for s in e.get("sources", []) if str(s.get("url", "")).startswith("http")), None)})
    return {"items": items, "source": "NASA EONET"}


async def network(target: str) -> dict:
    """À quel réseau appartient une IP publique, ou qui exploite un numéro d'AS (RIPEstat)."""
    t = target.strip().upper()
    base = "https://stat.ripe.net/data"
    async with _client(30) as c:
        async def get(call: str, res: str) -> dict:
            r = await c.get(f"{base}/{call}/data.json", params={"resource": res, "sourceapp": "osint-hub"})
            r.raise_for_status()
            return r.json().get("data") or {}
        prefix = None
        if t.removeprefix("AS").isdigit():
            asns = [t.removeprefix("AS")]
        else:
            try:
                ip = ipaddress.ip_address(t)
            except ValueError:
                raise ValueError("Indiquez une adresse IP publique ou un numéro d'AS (ex. AS3215).") from None
            if not ip.is_global:
                raise ValueError("Adresse privée : rien de public à consulter.")
            info = await get("network-info", str(ip))
            asns, prefix = [str(a) for a in info.get("asns") or []], info.get("prefix")
        items = []
        for a in asns[:5]:
            o = await get("as-overview", f"AS{a}")
            p = await get("announced-prefixes", f"AS{a}")
            pre = [x["prefix"] for x in p.get("prefixes") or []]
            items.append({"asn": f"AS{a}", "holder": o.get("holder"), "announced": bool(o.get("announced")), "prefix": prefix,
                          "n_prefixes": len(pre), "examples": ", ".join(pre[:6]), "url": f"https://stat.ripe.net/AS{a}"})
    return {"items": items, "source": "RIPEstat (RIPE NCC)"}


async def mail_security(domain: str) -> dict:
    """Protections publiques d'un domaine contre l'usurpation : SPF, DMARC, DNSSEC, CAA, MTA-STS (lecture DNS)."""
    d = domain.strip().lower().removeprefix("https://").removeprefix("http://").split("/")[0]
    if not CrtSh.looks_like_domain(d):
        raise ValueError("Nom de domaine invalide.")
    async with _client() as c:
        async def q(name: str, typ: str, code: int) -> list[str]:
            r = await c.get("https://dns.google/resolve", params={"name": name, "type": typ})
            r.raise_for_status()
            return [a["data"].replace('" "', "").strip('"') for a in r.json().get("Answer", []) if a.get("type") == code]
        mx, txt = await q(d, "MX", 15), await q(d, "TXT", 16)
        dmarc = [x for x in await q(f"_dmarc.{d}", "TXT", 16) if x.lower().startswith("v=dmarc1")]
        sts = [x for x in await q(f"_mta-sts.{d}", "TXT", 16) if x.lower().startswith("v=stsv1")]
        ds, caa = await q(d, "DS", 43), await q(d, "CAA", 257)
    spf = [x for x in txt if x.lower().startswith("v=spf1")]
    tags = dict(p.strip().split("=", 1) for p in (dmarc[0].split(";") if dmarc else []) if "=" in p)
    policy = tags.get("p", "").strip().lower()
    spf_end = spf[0].split()[-1] if spf else ""

    def row(check, ok, value, note):
        return {"check": check, "state": "bon" if ok else "à renforcer", "value": value[:200], "note": note}
    items = [
        row("SPF", len(spf) == 1 and spf_end not in ("+all", "?all", "all"), spf[0] if spf else "absent",
            "Plusieurs SPF : configuration invalide" if len(spf) > 1 else "Liste les serveurs autorisés à envoyer"),
        # la politique suffit : les adresses de rapport (rua, ruf) ne sont pas affichées
        row("DMARC", policy in ("quarantine", "reject"), f"p={policy}" if policy else "absent", "Que faire d'un message usurpé"),
        row("DNSSEC", bool(ds), "signé" if ds else "absent", "Protège les réponses DNS contre la falsification"),
        row("CAA", bool(caa), ", ".join(caa) or "absent", "Limite les autorités qui peuvent émettre un certificat"),
        row("MTA-STS", bool(sts), "présent" if sts else "absent", "Impose le chiffrement entre serveurs de messagerie")]
    return {"items": items, "domain": d, "mx": mx, "source": "Google DNS (enregistrements publics)",
            "note": f"Messagerie : {', '.join(m.split()[-1].rstrip('.') for m in mx[:3]) or 'aucun serveur MX'}"}


_KEV: dict = {"at": 0.0, "rows": []}


async def _kev(c: httpx.AsyncClient) -> list[dict]:
    import time
    if not _KEV["rows"] or time.monotonic() - _KEV["at"] > 6 * 3600:
        r = await c.get("https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json")
        r.raise_for_status()
        _KEV.update(at=time.monotonic(), rows=r.json().get("vulnerabilities", []))
    return _KEV["rows"]


async def exploited(search: str = "") -> dict:
    """Vulnérabilités réellement exploitées par des attaquants (catalogue KEV de la CISA) et probabilité EPSS."""
    words = search.lower().split()
    async with _client(40) as c:
        rows = [v for v in await _kev(c) if all(w in f"{v['cveID']} {v['vendorProject']} {v['product']} {v['vulnerabilityName']}".lower() for w in words)]
        rows = sorted(rows, key=lambda v: v["dateAdded"], reverse=True)
        top, scores = rows[:80], {}
        if top:
            r = await c.get("https://api.first.org/data/v1/epss", params={"cve": ",".join(v["cveID"] for v in top)})
            if r.status_code == 200:  # EPSS est un complément : son absence ne bloque pas la liste
                scores = {x["cve"]: float(x["epss"]) for x in r.json().get("data", [])}
    return {"items": [{"cve": v["cveID"], "vendor": v["vendorProject"], "product": v["product"], "name": v["vulnerabilityName"],
                       "added": v["dateAdded"], "ransomware": v.get("knownRansomwareCampaignUse") == "Known",
                       "epss": f"{scores[v['cveID']]:.0%}" if v["cveID"] in scores else None,
                       "url": f"https://nvd.nist.gov/vuln/detail/{v['cveID']}"} for v in top],
            "count": len(rows), "source": "CISA KEV · FIRST EPSS"}


async def weather_past(lat: float, lon: float, date: str) -> dict:
    """Météo heure par heure d'un jour passé : vérifier la date d'une photo ou d'une vidéo d'événement."""
    _check_coords(lat, lon)
    try:
        datetime.strptime(date, "%Y-%m-%d")
    except ValueError:
        raise ValueError("Date attendue au format AAAA-MM-JJ.") from None
    async with _client(30) as c:
        r = await c.get("https://archive-api.open-meteo.com/v1/archive", params={
            "latitude": lat, "longitude": lon, "start_date": date, "end_date": date, "timezone": "UTC",
            "hourly": "temperature_2m,cloud_cover,precipitation,snowfall,wind_speed_10m,wind_direction_10m"})
        if r.status_code == 400:
            raise ValueError(f"Date non disponible : {r.json().get('reason', 'hors période')}")
        r.raise_for_status()
    h = r.json()["hourly"]
    return {"items": [{"time": h["time"][i][11:16], "temp": h["temperature_2m"][i], "cloud": h["cloud_cover"][i], "rain": h["precipitation"][i],
                       "snow": h["snowfall"][i], "wind": h["wind_speed_10m"][i], "wind_dir": h["wind_direction_10m"][i]}
                      for i in range(len(h["time"]))],
            "source": "Open-Meteo (réanalyse ERA5, CC BY 4.0)", "note": "Valeurs modélisées sur une maille de plusieurs kilomètres, heures UTC"}


async def space_weather() -> dict:
    """Activité géomagnétique (indice Kp) : peut expliquer des perturbations GPS, radio ou satellite."""
    async with _client() as c:
        r = await c.get("https://services.swpc.noaa.gov/products/noaa-planetary-k-index.json")
        r.raise_for_status()

    def level(k: float) -> str:
        return "calme" if k < 4 else "active" if k < 5 else f"tempête G{min(int(k) - 4, 5)}"
    rows = [x for x in r.json() if isinstance(x, dict)]
    return {"items": [{"time": x["time_tag"][:16], "kp": float(x["Kp"]), "level": level(float(x["Kp"]))} for x in reversed(rows)],
            "source": "NOAA SWPC (domaine public)"}


TOOLS = {"quakes": quakes, "fires": fires, "aircraft": aircraft, "ships": ships, "satellites": satellites, "host": host,
         "wiki_near": wiki_near, "disasters": disasters, "natural_events": natural_events, "network": network,
         "mail_security": mail_security, "exploited": exploited, "weather_past": weather_past, "space_weather": space_weather}
