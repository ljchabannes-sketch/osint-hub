import { useState } from "react";
import { rpc } from "./api";

const TABS = { quakes: "Séismes", fires: "Feux (FIRMS)", aircraft: "Trafic aérien", ships: "Navires", satellites: "Satellites", host: "IP et domaine exposés", wiki: "Lieux documentés", sun: "Soleil et ombres", exif: "Métadonnées d'image", rdap: "Domaine (RDAP)", infra: "Infrastructures (OSM)", crowd: "Estimation de foule", dorks: "Recherche avancée", disasters: "Catastrophes (GDACS)", natural: "Événements naturels", network: "Réseau (IP, AS)", mail: "Protections d'un domaine", exploited: "Failles exploitées", weather: "Météo passée", space: "Météo spatiale" } as const;
type Tab = keyof typeof TABS;

function useCall<T>() {
  const [data, setData] = useState<T | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const run = async (method: string, params: Record<string, unknown>) => {
    setBusy(true); setErr("");
    try { setData(await rpc<T>(method, params)); } catch (x) { setErr(String(x)); setData(null); } finally { setBusy(false); }
  };
  return { data, err, busy, run };
}

export function BuiltinTools() {
  const [tab, setTab] = useState<Tab>("quakes");
  return (
    <section className="card">
      <h3>Outils intégrés</h3>
      <div className="chips">{(Object.keys(TABS) as Tab[]).map((t) => <button key={t} className={`chip ${tab === t ? "on" : ""}`} onClick={() => setTab(t)}>{TABS[t]}</button>)}</div>
      {tab in LIVE && <LiveTool key={tab} spec={LIVE[tab as keyof typeof LIVE]} />}
      {tab === "sun" && <Sun />}{tab === "exif" && <Exif />}{tab === "rdap" && <Rdap />}
      {tab === "infra" && <Infra />}{tab === "crowd" && <Crowd />}{tab === "dorks" && <Dorks />}
    </section>
  );
}

type SunR = { azimuth: number; elevation: number; daylight: boolean; shadow_length_m: number | null; shadow_direction: number; utc: string };
function Sun() {
  const [lat, setLat] = useState("48.85"); const [lon, setLon] = useState("2.35");
  const [when, setWhen] = useState(new Date().toISOString().slice(0, 16)); const [h, setH] = useState("10");
  const c = useCall<{ now: SunR; day: SunR[] }>();
  return (<>
    <p className="muted small">Retrouver l'heure ou l'orientation d'une prise de vue à partir des ombres. Heure en UTC.</p>
    <div className="row">
      <input value={lat} onChange={(e) => setLat(e.target.value)} placeholder="latitude" style={{ width: 90 }} />
      <input value={lon} onChange={(e) => setLon(e.target.value)} placeholder="longitude" style={{ width: 90 }} />
      <input type="datetime-local" value={when} onChange={(e) => setWhen(e.target.value)} />
      <input value={h} onChange={(e) => setH(e.target.value)} style={{ width: 70 }} title="hauteur de l'objet (m)" /> m
      <button disabled={c.busy} onClick={() => c.run("tool_sun", { lat: +lat, lon: +lon, when: `${when}:00+00:00`, height_m: +h })}>Calculer</button>
    </div>
    {c.err && <p className="error">{c.err}</p>}
    {c.data && (<>
      <p>{c.data.now.daylight ? <>Soleil à <b>{c.data.now.elevation}°</b> d'élévation, azimut <b>{c.data.now.azimuth}°</b> · ombre de <b>{c.data.now.shadow_length_m ?? "—"} m</b> orientée à {c.data.now.shadow_direction}°</> : "Le soleil est couché."}</p>
      <table className="mini"><thead><tr><th>UTC</th><th>Élévation</th><th>Azimut</th><th>Ombre ({h} m)</th><th>Direction</th></tr></thead>
        <tbody>{c.data.day.map((r) => <tr key={r.utc}><td>{r.utc.slice(11, 16)}</td><td>{r.elevation}°</td><td>{r.azimuth}°</td><td>{r.shadow_length_m ?? "—"} m</td><td>{r.shadow_direction}°</td></tr>)}</tbody></table>
    </>)}
  </>);
}

function Exif() {
  const c = useCall<{ format: string; size: number[]; tags: Record<string, string>; gps: { lat: number; lon: number; precision: string } | null; warning: string }>();
  const pick = (f: File | undefined) => {
    if (!f) return;
    const r = new FileReader(); r.onload = () => c.run("tool_exif", { image_b64: String(r.result) }); r.readAsDataURL(f);
  };
  return (<>
    <p className="muted small">L'image est lue sur votre machine, rien n'est envoyé. Le GPS est arrondi au niveau ville. N'analysez pas d'images de particuliers, d'enfants ou de lieux privés.</p>
    <input type="file" accept="image/*" onChange={(e) => pick(e.target.files?.[0])} />
    {c.err && <p className="error">{c.err}</p>}
    {c.data && (<>
      <p>{c.data.format} · {c.data.size.join(" × ")} px</p>
      {Object.keys(c.data.tags).length === 0 ? <p className="muted">Aucune métadonnée (souvent retirée par les réseaux sociaux).</p> :
        <table className="mini"><tbody>{Object.entries(c.data.tags).map(([k, v]) => <tr key={k}><td>{k}</td><td>{v}</td></tr>)}</tbody></table>}
      {c.data.gps && <p>Position approximative : {c.data.gps.lat}, {c.data.gps.lon} <span className="muted small">({c.data.gps.precision})</span> · <a href={`https://www.openstreetmap.org/#map=10/${c.data.gps.lat}/${c.data.gps.lon}`} target="_blank" rel="noreferrer">voir la zone</a></p>}
    </>)}
  </>);
}

function Rdap() {
  const [d, setD] = useState("");
  const c = useCall<{ domain: string; found: boolean; status?: string[]; registered?: string; expires?: string; updated?: string; nameservers?: string[]; entities?: { roles: string[]; name: string }[]; source?: string }>();
  return (<>
    <p className="muted small">Données d'enregistrement officielles (protocole RDAP de l'ICANN). Seules les organisations sont affichées.</p>
    <div className="row"><input value={d} placeholder="exemple.com" onChange={(e) => setD(e.target.value)} />
      <button disabled={c.busy || !d} onClick={() => c.run("tool_rdap", { domain: d })}>Consulter</button></div>
    {c.err && <p className="error">{c.err}</p>}
    {c.data && (!c.data.found ? <p>Domaine non enregistré.</p> : (
      <table className="mini"><tbody>
        <tr><td>Créé</td><td>{c.data.registered}</td></tr><tr><td>Expire</td><td>{c.data.expires}</td></tr>
        <tr><td>Modifié</td><td>{c.data.updated}</td></tr><tr><td>Statut</td><td>{c.data.status?.join(", ")}</td></tr>
        <tr><td>Serveurs DNS</td><td>{c.data.nameservers?.join(", ")}</td></tr>
        {c.data.entities?.map((e, k) => <tr key={k}><td>{e.roles.join(", ")}</td><td>{e.name}</td></tr>)}
        <tr><td>Source</td><td><a href={c.data.source} target="_blank" rel="noreferrer">{c.data.source}</a></td></tr>
      </tbody></table>))}
  </>);
}

const KINDS = { power: "Énergie", telecom: "Télécoms", transport: "Transports", industry: "Industrie", military: "Militaire" };
function Infra() {
  const [place, setPlace] = useState(""); const [r, setR] = useState("5");
  const [kinds, setKinds] = useState<string[]>(["power", "telecom", "transport"]);
  const c = useCall<{ place: string; found: boolean; items: { name: string; kind: string; operator: string | null; url: string }[]; license: string }>();
  return (<>
    <p className="muted small">Sites d'infrastructure autour d'une ville ou d'un site, depuis OpenStreetMap.</p>
    <div className="row">
      <input value={place} placeholder="ville ou site" onChange={(e) => setPlace(e.target.value)} />
      <input value={r} onChange={(e) => setR(e.target.value)} style={{ width: 60 }} /> km
      {Object.entries(KINDS).map(([k, l]) => <label key={k} className="small"><input type="checkbox" checked={kinds.includes(k)} onChange={(e) => setKinds(e.target.checked ? [...kinds, k] : kinds.filter((x) => x !== k))} /> {l}</label>)}
      <button disabled={c.busy || !place} onClick={() => c.run("tool_infra", { place, kinds, radius_km: +r })}>{c.busy ? "Recherche…" : "Chercher"}</button>
    </div>
    {c.err && <p className="error">{c.err}</p>}
    {c.data && (!c.data.found ? <p>Lieu introuvable.</p> : (<>
      <p>{c.data.items.length} site(s) autour de {c.data.place}</p>
      <table className="mini"><tbody>{c.data.items.slice(0, 200).map((i, k) => <tr key={k}><td><a href={i.url} target="_blank" rel="noreferrer">{i.name}</a></td><td>{i.kind}</td><td>{i.operator ?? ""}</td></tr>)}</tbody></table>
      <p className="muted small">{c.data.license}</p>
    </>))}
  </>);
}

function Crowd() {
  const [l, setL] = useState(""); const [w, setW] = useState(""); const [a, setA] = useState("");
  const c = useCall<{ area_m2: number; estimates: Record<string, number>; note: string }>();
  return (<>
    <p className="muted small">Surface en m², ou longueur × largeur (mesurées sur une carte).</p>
    <div className="row">
      <input value={a} placeholder="surface m²" onChange={(e) => setA(e.target.value)} style={{ width: 110 }} /> ou
      <input value={l} placeholder="longueur m" onChange={(e) => setL(e.target.value)} style={{ width: 100 }} /> ×
      <input value={w} placeholder="largeur m" onChange={(e) => setW(e.target.value)} style={{ width: 100 }} />
      <button onClick={() => c.run("tool_crowd", a ? { area_m2: +a } : { length_m: +l, width_m: +w })}>Estimer</button>
    </div>
    {c.data && <><p>{c.data.area_m2.toLocaleString("fr")} m² : {Object.entries(c.data.estimates).map(([k, v]) => `${k} ≈ ${v.toLocaleString("fr")}`).join(" · ")}</p><p className="muted small">{c.data.note}</p></>}
  </>);
}

function Dorks() {
  const [n, setN] = useState(""); const [d, setD] = useState("");
  const c = useCall<{ label: string; query: string; url: string; ddg: string }[]>();
  return (<>
    <p className="muted small">Requêtes de recherche avancée sur une organisation ; elles s'ouvrent dans votre navigateur.</p>
    <div className="row">
      <input value={n} placeholder="organisation" onChange={(e) => setN(e.target.value)} />
      <input value={d} placeholder="domaine" onChange={(e) => setD(e.target.value)} />
      <button disabled={!n && !d} onClick={() => c.run("tool_dorks", { name: n, domain: d })}>Générer</button>
    </div>
    {c.err && <p className="error">{c.err}</p>}
    {c.data?.map((x) => <div key={x.query} className="row"><b className="small">{x.label}</b><code className="small">{x.query}</code><a href={x.url} target="_blank" rel="noreferrer">Google</a><a href={x.ddg} target="_blank" rel="noreferrer">DuckDuckGo</a></div>)}
  </>);
}

// ---------- outils temps réel (formulaire + tableau génériques) ----------
type Field = { k: string; label: string; def: string; options?: Record<string, string>; num?: boolean };
type Col = [string, string];
type LiveSpec = { tool: string; help: string; fields: Field[]; cols: Col[]; mapKey?: boolean; key?: string };
const LL: Field[] = [{ k: "lat", label: "latitude", def: "48.85", num: true }, { k: "lon", label: "longitude", def: "2.35", num: true }];
const LIVE: Record<string, LiveSpec> = {
  quakes: { tool: "quakes", help: "Séismes récents dans le monde (USGS).", fields: [
    { k: "min_mag", label: "magnitude", def: "4.5", options: { "1.0": "≥ 1", "2.5": "≥ 2,5", "4.5": "≥ 4,5", majeurs: "majeurs" } },
    { k: "period", label: "période", def: "day", options: { hour: "1 h", day: "24 h", week: "7 j", month: "30 j" } }],
    cols: [["mag", "Mag."], ["place", "Lieu"], ["depth_km", "Prof. km"], ["time", "UTC"], ["tsunami", "Tsunami"]], mapKey: true },
  fires: { tool: "fires", key: "firms", help: "Foyers détectés par satellite (VIIRS). Clé gratuite NASA FIRMS, à enregistrer dans « IA et clés ».", fields: [...LL,
    { k: "radius_km", label: "rayon km", def: "50", num: true }, { k: "days", label: "jours", def: "1", num: true }],
    cols: [["date", "Date UTC"], ["confidence", "Confiance"], ["frp_mw", "Puissance MW"], ["daynight", "J/N"]], mapKey: true },
  aircraft: { tool: "aircraft", help: "Données ADS-B publiques. 7500 détournement, 7600 panne radio, 7700 urgence.", fields: [
    { k: "mode", label: "mode", def: "area", options: { area: "autour d'un point", military: "militaires", emergency: "urgences (squawk)" } }, ...LL,
    { k: "radius_nm", label: "rayon NM", def: "25", num: true }],
    cols: [["callsign", "Vol"], ["registration", "Immat."], ["type", "Type"], ["alt_ft", "Alt. ft"], ["speed_kt", "Vit. kt"], ["squawk", "Squawk"], ["emergency", "Urgence"]], mapKey: true },
  ships: { tool: "ships", help: "Positions AIS (couverture Baltique, Digitraffic). Exemple : Helsinki 60.16, 24.95.", fields: [
    { k: "lat", label: "latitude", def: "60.16", num: true }, { k: "lon", label: "longitude", def: "24.95", num: true }, { k: "radius_km", label: "rayon km", def: "20", num: true }],
    cols: [["name", "Nom"], ["mmsi", "MMSI"], ["destination", "Destination"], ["speed_kn", "Vit. nd"], ["course", "Cap"]], mapKey: true },
  satellites: { tool: "satellites", help: "Catalogue orbital public (CelesTrak).", fields: [
    { k: "group", label: "groupe", def: "stations", options: { stations: "Stations", weather: "Météo", gnss: "GNSS", starlink: "Starlink", military: "Militaires", science: "Science", resource: "Observation", geo: "Géostationnaires", "last-30-days": "Lancés (30 j)" } },
    { k: "search", label: "nom", def: "" }],
    cols: [["name", "Nom"], ["norad", "NORAD"], ["altitude_km", "Alt. km"], ["inclination", "Incl."], ["period_min", "Période min"], ["epoch", "Époque"]] },
  host: { tool: "host", help: "DNS et ports/services déjà indexés publiquement (Shodan InternetDB). Aucun scan n'est lancé.", fields: [{ k: "target", label: "IP ou domaine", def: "" }], cols: [] },
  wiki: { tool: "wiki_near", help: "Articles Wikipédia géolocalisés autour d'un point (sites, bâtiments, institutions).", fields: [...LL, { k: "radius_m", label: "rayon m", def: "2000", num: true }],
    cols: [["title", "Article"], ["dist_m", "Distance m"]], mapKey: true },
  disasters: { tool: "disasters", help: "Séismes, cyclones, inondations, volcans, sécheresses et feux, avec niveau d'alerte humanitaire (GDACS).", fields: [
    { k: "level", label: "alerte", def: "orange", options: { rouge: "rouge", orange: "orange et rouge", toutes: "toutes" } }],
    cols: [["kind", "Type"], ["name", "Événement"], ["level", "Alerte"], ["severity", "Gravité"], ["from", "Début"], ["to", "Fin"]], mapKey: true },
  natural: { tool: "natural_events", help: "Événements naturels en cours suivis par satellite (NASA EONET).", fields: [
    { k: "category", label: "type", def: "", options: { "": "tous", wildfires: "feux", severeStorms: "tempêtes", volcanoes: "volcans", floods: "inondations", seaLakeIce: "glaces", dustHaze: "poussières", landslides: "glissements" } }],
    cols: [["title", "Événement"], ["category", "Type"], ["date", "Dernière position"]], mapKey: true },
  network: { tool: "network", help: "Opérateur d'une adresse IP publique, ou plages annoncées par un numéro d'AS (RIPEstat).", fields: [{ k: "target", label: "IP ou AS (ex. AS3215)", def: "" }],
    cols: [["asn", "AS"], ["holder", "Opérateur"], ["prefix", "Plage de l'IP"], ["n_prefixes", "Plages annoncées"], ["examples", "Exemples"]] },
  mail: { tool: "mail_security", help: "Protections publiques contre l'usurpation : SPF, DMARC, DNSSEC, CAA, MTA-STS. Simple lecture DNS.", fields: [{ k: "domain", label: "domaine", def: "" }],
    cols: [["check", "Protection"], ["state", "État"], ["value", "Valeur"], ["note", "Rôle"]] },
  exploited: { tool: "exploited", help: "Vulnérabilités réellement exploitées (catalogue KEV de la CISA) et probabilité d'exploitation à 30 jours (EPSS).", fields: [{ k: "search", label: "éditeur, produit ou CVE", def: "" }],
    cols: [["cve", "CVE"], ["vendor", "Éditeur"], ["product", "Produit"], ["name", "Faille"], ["added", "Ajoutée"], ["epss", "EPSS"], ["ransomware", "Rançongiciel"]] },
  weather: { tool: "weather_past", help: "Météo heure par heure d'un jour passé : utile pour vérifier la date d'une photo ou d'une vidéo d'événement.", fields: [...LL, { k: "date", label: "date (AAAA-MM-JJ)", def: "2024-05-01" }],
    cols: [["time", "UTC"], ["temp", "°C"], ["cloud", "Nuages %"], ["rain", "Pluie mm"], ["snow", "Neige cm"], ["wind", "Vent km/h"], ["wind_dir", "Direction °"]] },
  space: { tool: "space_weather", help: "Indice géomagnétique Kp (NOAA) : une tempête peut perturber GPS, radio et satellites.", fields: [],
    cols: [["time", "UTC"], ["kp", "Kp"], ["level", "Niveau"]] },
};

type Row = Record<string, unknown> & { url?: string; lat?: number; lon?: number };
function LiveTool({ spec }: { spec: LiveSpec }) {
  const [v, setV] = useState<Record<string, string>>(Object.fromEntries(spec.fields.map((f) => [f.k, f.def])));
  const c = useCall<{ items?: Row[]; hosts?: { ip: string; ports: number[]; hostnames?: string[]; vulns?: string[]; cpes?: string[]; tags?: string[] }[]; dns?: Record<string, string[]>; source: string; count?: number; note?: string }>();
  const params = Object.fromEntries(spec.fields.map((f) => [f.k, f.num ? Number(v[f.k]) : v[f.k]]));
  const fmt = (x: unknown) => (x === true ? "oui" : x === false || x == null ? "" : String(x));
  return (<>
    <p className="muted small">{spec.help}</p>
    <div className="row">
      {spec.fields.map((f) => f.options
        ? <select key={f.k} value={v[f.k]} onChange={(e) => setV({ ...v, [f.k]: e.target.value })}>{Object.entries(f.options).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>
        : <input key={f.k} value={v[f.k]} placeholder={f.label} title={f.label} style={{ width: f.num ? 90 : 220 }} onChange={(e) => setV({ ...v, [f.k]: e.target.value })} />)}
      <button disabled={c.busy} onClick={() => c.run("live", { tool: spec.tool, ...params })}>{c.busy ? "…" : "Interroger"}</button>
    </div>
    {c.err && <p className="error">{c.err}</p>}
    {c.data && spec.tool === "host" && (<>
      {Object.entries(c.data.dns ?? {}).filter(([, a]) => a.length).map(([t, a]) => <div key={t} className="small"><b>{t}</b> {a.join(" · ")}</div>)}
      {c.data.hosts?.map((h) => <div key={h.ip} className="alert"><b>{h.ip}</b><div>Ports : {h.ports.join(", ") || "aucun indexé"}</div>
        {h.hostnames?.length ? <div className="small">Noms : {h.hostnames.slice(0, 10).join(", ")}</div> : null}
        {h.cpes?.length ? <div className="small">Logiciels : {h.cpes.join(", ")}</div> : null}
        {h.vulns?.length ? <div className="small error">Vulnérabilités connues : {h.vulns.slice(0, 15).join(", ")}</div> : null}</div>)}
    </>)}
    {c.data?.items && (<>
      <p className="small">{c.data.count ?? c.data.items.length} résultat(s) · {c.data.source}{c.data.note ? ` · ${c.data.note}` : ""}</p>
      <table className="mini"><thead><tr>{spec.cols.map(([, l]) => <th key={l}>{l}</th>)}{spec.mapKey && <th>Carte</th>}<th></th></tr></thead>
        <tbody>{c.data.items.slice(0, 300).map((r, k) => <tr key={k}>
          {spec.cols.map(([key]) => <td key={key}>{fmt(r[key])}</td>)}
          {spec.mapKey && <td>{r.lat != null && <a href={`https://www.openstreetmap.org/?mlat=${r.lat}&mlon=${r.lon}#map=9/${r.lat}/${r.lon}`} target="_blank" rel="noreferrer">voir</a>}</td>}
          <td>{r.url && <a href={r.url} target="_blank" rel="noreferrer">source</a>}</td></tr>)}</tbody></table>
    </>)}
  </>);
}
