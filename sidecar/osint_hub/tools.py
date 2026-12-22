"""Outils intégrés, écrits pour OSINT Hub à partir de données ouvertes (aucun code tiers copié).

- sun : position du soleil et longueur des ombres (calcul local, algorithme NOAA simplifié).
- exif : métadonnées d'une image, lues localement. Les coordonnées GPS sont arrondies au niveau ville
  (≈ 10 km), conformément au périmètre : pas de localisation précise d'un lieu de vie.
- rdap : enregistrement d'un domaine via RDAP (protocole officiel de l'ICANN).
- infra : infrastructures autour d'un lieu via OpenStreetMap (Nominatim + Overpass).
- crowd : estimation de foule (surface × densité).
- dorks : requêtes de recherche avancée, ouvertes dans le navigateur.
"""
from __future__ import annotations

import base64
import io
import math
from datetime import datetime, timezone
from urllib.parse import quote_plus

import httpx

from .connectors.base import USER_AGENT
from .connectors.sources import CrtSh
from .policy import check_query


# ---------- soleil ----------
def sun(lat: float, lon: float, when: str, height_m: float = 10.0) -> dict:
    """Azimut et élévation du soleil ; longueur et direction de l'ombre d'un objet de hauteur donnée."""
    t = datetime.fromisoformat(when.replace("Z", "+00:00"))
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    t = t.astimezone(timezone.utc)
    doy = t.timetuple().tm_yday
    hour = t.hour + t.minute / 60 + t.second / 3600
    g = 2 * math.pi / 365 * (doy - 1 + (hour - 12) / 24)
    eqtime = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g)
                       - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g))
    decl = (0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g) - 0.006758 * math.cos(2 * g)
            + 0.000907 * math.sin(2 * g) - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g))
    tst = hour * 60 + eqtime + 4 * lon
    ha = math.radians(tst / 4 - 180)
    la = math.radians(lat)
    cos_zen = math.sin(la) * math.sin(decl) + math.cos(la) * math.cos(decl) * math.cos(ha)
    zen = math.acos(max(-1.0, min(1.0, cos_zen)))
    elev = 90 - math.degrees(zen)
    az = math.degrees(math.atan2(math.sin(ha), math.cos(ha) * math.sin(la) - math.tan(decl) * math.cos(la))) + 180
    az %= 360
    shadow = height_m / math.tan(math.radians(elev)) if elev > 0.5 else None
    return {"azimuth": round(az, 1), "elevation": round(elev, 1), "daylight": elev > 0,
            "shadow_length_m": round(shadow, 1) if shadow else None,
            "shadow_direction": round((az + 180) % 360, 1), "utc": t.isoformat(timespec="minutes")}


def sun_day(lat: float, lon: float, date: str) -> list[dict]:
    """Courbe de la journée, toutes les 30 min (pour retrouver une heure à partir d'une ombre)."""
    out = []
    for m in range(0, 24 * 60, 30):
        r = sun(lat, lon, f"{date}T{m // 60:02d}:{m % 60:02d}:00+00:00")
        if r["daylight"]:
            out.append(r)
    return out


# ---------- EXIF ----------
def _deg(v, ref) -> float:
    d, m, s = (float(x) for x in v)
    x = d + m / 60 + s / 3600
    return -x if ref in ("S", "W") else x


def exif(image_b64: str) -> dict:
    from PIL import ExifTags, Image
    raw = base64.b64decode(image_b64.split(",")[-1])
    img = Image.open(io.BytesIO(raw))
    tags = {}
    ex = img.getexif()
    for k, v in ex.items():
        tags[ExifTags.TAGS.get(k, str(k))] = v
    for k, v in ex.get_ifd(0x8769).items():  # sous-répertoire Exif (dates, réglages)
        tags[ExifTags.TAGS.get(k, str(k))] = v
    gps = {ExifTags.GPSTAGS.get(k, k): v for k, v in ex.get_ifd(0x8825).items()}
    keep = ["Make", "Model", "LensModel", "Software", "DateTimeOriginal", "DateTime", "OffsetTimeOriginal",
            "ExposureTime", "FNumber", "ISOSpeedRatings", "FocalLength", "ImageDescription", "Artist", "Copyright"]
    out = {k: str(tags[k]) for k in keep if k in tags}
    loc = None
    if "GPSLatitude" in gps and "GPSLongitude" in gps:
        lat = _deg(gps["GPSLatitude"], gps.get("GPSLatitudeRef", "N"))
        lon = _deg(gps["GPSLongitude"], gps.get("GPSLongitudeRef", "E"))
        loc = {"lat": round(lat, 1), "lon": round(lon, 1),
               "precision": "arrondi à ~10 km (niveau ville), règle du projet"}
    return {"format": img.format, "size": list(img.size), "tags": out, "gps": loc,
            "warning": "N'analysez pas d'images de particuliers, d'enfants ou de lieux privés."}


# ---------- RDAP ----------
async def rdap(domain: str) -> dict:
    d = domain.strip().lower().removeprefix("www.")
    if not CrtSh.looks_like_domain(d):
        raise ValueError("Nom de domaine invalide.")
    async with httpx.AsyncClient(timeout=15, follow_redirects=True, headers={"User-Agent": USER_AGENT}) as c:
        r = await c.get(f"https://rdap.org/domain/{d}")
        if r.status_code == 404:
            return {"domain": d, "found": False}
        r.raise_for_status()
        j = r.json()
    events = {e.get("eventAction"): (e.get("eventDate") or "")[:10] for e in j.get("events", [])}
    ents = []
    for e in j.get("entities", []):
        roles = e.get("roles", [])
        # uniquement les organisations (registrar, titulaire personne morale) ; les noms de particuliers sont expurgés
        name = next((v[3] for v in (e.get("vcardArray") or [None, []])[1] if v[0] in ("fn", "org")), None)
        kind = next((v[3] for v in (e.get("vcardArray") or [None, []])[1] if v[0] == "kind"), "")
        if "registrar" in roles or kind == "org":
            ents.append({"roles": roles, "name": name})
    return {"domain": d, "found": True, "status": j.get("status", []), "registered": events.get("registration"),
            "expires": events.get("expiration"), "updated": events.get("last changed"),
            "nameservers": [n.get("ldhName", "").lower() for n in j.get("nameservers", [])], "entities": ents,
            "source": f"https://rdap.org/domain/{d}"}


# ---------- infrastructures OSM ----------
INFRA = {
    "power": 'nwr["power"~"plant|substation"]',
    "telecom": 'nwr["man_made"~"mast|tower"]["tower:type"~"communication"];nwr["telecom"]',
    "transport": 'nwr["aeroway"~"aerodrome"];nwr["railway"="station"];nwr["harbour"]',
    "industry": 'nwr["landuse"="industrial"]["name"];nwr["man_made"~"works|petroleum_well|storage_tank"]["name"]',
    "military": 'nwr["military"]["name"];nwr["landuse"="military"]["name"]',
}


OVERPASS = ["https://overpass-api.de/api/interpreter", "https://overpass.private.coffee/api/interpreter",
            "https://maps.mail.ru/osm/tools/overpass/api/interpreter"]


async def infra(place: str, kinds: list[str] | None = None, radius_km: float = 5) -> dict:
    v = check_query(place)
    if not v.allowed:
        raise ValueError(v.reason)
    kinds = [k for k in (kinds or list(INFRA)) if k in INFRA]
    radius = int(min(max(radius_km, 0.5), 25) * 1000)
    async with httpx.AsyncClient(timeout=60, headers={"User-Agent": USER_AGENT}) as c:
        g = await c.get("https://nominatim.openstreetmap.org/search",
                        params={"q": place, "format": "json", "limit": 1})
        g.raise_for_status()
        hits = g.json()
        if not hits:
            return {"place": place, "found": False, "items": []}
        lat, lon = float(hits[0]["lat"]), float(hits[0]["lon"])
        parts = "".join(f"{q}(around:{radius},{lat},{lon});" for k in kinds for q in INFRA[k].split(";"))
        q = {"data": f"[out:json][timeout:50];({parts});out center 200;"}
        r = None
        for url in OVERPASS:  # serveur principal puis miroirs publics, souvent surchargés
            try:
                r = await c.post(url, data=q)
                if r.status_code == 200 and r.text.lstrip().startswith("{"):
                    break
                r = None
            except httpx.HTTPError:
                r = None
        if r is None:
            raise RuntimeError("Serveurs Overpass indisponibles, réessayez dans une minute.")
    items = []
    for e in r.json().get("elements", []):
        t = e.get("tags", {})
        c_ = e.get("center") or {"lat": e.get("lat"), "lon": e.get("lon")}
        kind = next((k for k in ("power", "telecom", "aeroway", "railway", "military", "man_made", "landuse", "harbour")
                     if k in t), "autre")
        items.append({"name": t.get("name") or t.get("operator") or "(sans nom)", "kind": f"{kind}={t.get(kind, '')}",
                      "operator": t.get("operator"), "lat": c_.get("lat"), "lon": c_.get("lon"),
                      "url": f"https://www.openstreetmap.org/{e['type']}/{e['id']}"})
    return {"place": hits[0].get("display_name"), "found": True, "center": [lat, lon], "radius_m": radius,
            "items": items, "license": "© contributeurs OpenStreetMap, ODbL"}


# ---------- foule ----------
DENSITY = {"clairsemée": 0.5, "détendue": 1.0, "dense": 2.0, "très dense": 4.0}


def crowd(area_m2: float | None = None, length_m: float | None = None, width_m: float | None = None) -> dict:
    a = area_m2 or ((length_m or 0) * (width_m or 0))
    return {"area_m2": round(a), "estimates": {k: round(a * d) for k, d in DENSITY.items()},
            "note": "Densités en personnes/m² (méthode Jacobs). Au-delà de 4/m², foule compacte dangereuse."}


# ---------- dorks ----------
DORK_TEMPLATES = [
    ("Documents PDF du site", 'site:{d} filetype:pdf'),
    ("Tableurs publiés", 'site:{d} (filetype:xls OR filetype:xlsx OR filetype:csv)'),
    ("Présentations", 'site:{d} (filetype:ppt OR filetype:pptx)'),
    ("Rapports annuels", '"{n}" ("rapport annuel" OR "annual report") filetype:pdf'),
    ("Sous-domaines indexés", 'site:*.{d} -site:www.{d}'),
    ("Communiqués de presse", '"{n}" ("communiqué de presse" OR "press release")'),
    ("Marchés et appels d'offres", '"{n}" ("appel d\'offres" OR "attributaire" OR "tender")'),
    ("Mentions hors du site", '"{n}" -site:{d}'),
]


def dorks(name: str = "", domain: str = "") -> list[dict]:
    v = check_query(f"{name} {domain}")
    if not v.allowed:
        raise ValueError(v.reason)
    d, n = domain.strip().lower().removeprefix("www."), name.strip()
    out = []
    for label, tpl in DORK_TEMPLATES:
        if ("{d}" in tpl and not d) or ("{n}" in tpl and not n):
            continue
        q = tpl.format(d=d, n=n)
        out.append({"label": label, "query": q, "url": f"https://www.google.com/search?q={quote_plus(q)}",
                    "ddg": f"https://duckduckgo.com/?q={quote_plus(q)}"})
    return out
