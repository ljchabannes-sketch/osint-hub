import { useEffect, useRef, useState } from "react";
import maplibregl, { GeoJSONSource, Map as MlMap } from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import { rpc } from "./api";

type Row = Record<string, unknown> & { lat?: number; lon?: number };
type LayerId = "quakes" | "aircraft" | "military" | "emergency" | "ships" | "fires";

const LAYERS: Record<LayerId, { label: string; color: string; tool: string; params: (c: [number, number]) => Record<string, unknown>; title: (r: Row) => string; refresh?: number; local?: boolean }> = {
  quakes: { label: "Séismes (24 h, M ≥ 2,5)", color: "#e0a458", tool: "quakes", params: () => ({ min_mag: "2.5", period: "day" }),
    title: (r) => `M${r.mag} · ${r.place} · ${String(r.time).slice(0, 16).replace("T", " ")} UTC` },
  aircraft: { label: "Trafic aérien autour du centre", color: "#7cb7e8", tool: "aircraft", local: true, refresh: 30,
    params: ([lon, lat]) => ({ mode: "area", lat, lon, radius_nm: 150 }),
    title: (r) => `${r.callsign || "?"} · ${r.type ?? ""} · ${r.registration ?? ""} · ${r.alt_ft ?? "?"} ft · ${r.speed_kt ?? "?"} kt` },
  military: { label: "Aéronefs militaires (monde)", color: "#c9a0dc", tool: "aircraft", refresh: 60, params: () => ({ mode: "military" }),
    title: (r) => `${r.callsign || "?"} · ${r.type ?? ""} · ${r.alt_ft ?? "?"} ft` },
  emergency: { label: "Squawks d'urgence (monde)", color: "#ff5c5c", tool: "aircraft", refresh: 60, params: () => ({ mode: "emergency" }),
    title: (r) => `${r.callsign || "?"} · squawk ${r.squawk} (${r.emergency ?? ""}) · ${r.type ?? ""}` },
  ships: { label: "Navires (Baltique)", color: "#5fc4a8", tool: "ships", local: true, refresh: 60,
    params: ([lon, lat]) => ({ lat, lon, radius_km: 100 }),
    title: (r) => `${r.name ?? r.mmsi} · ${r.destination ?? ""} · ${r.speed_kn ?? "?"} nd` },
  fires: { label: "Feux (FIRMS, clé requise)", color: "#ff8a3d", tool: "fires", local: true,
    params: ([lon, lat]) => ({ lat, lon, radius_km: 300, days: 1 }),
    title: (r) => `Feu · ${r.date} · confiance ${r.confidence} · ${r.frp_mw} MW` },
};

const BASEMAPS = {
  satellite: { tiles: ["https://tiles.maps.eox.at/wmts/1.0.0/s2cloudless-2020_3857/default/g/{z}/{y}/{x}.jpg"], attribution: "Sentinel-2 cloudless 2020 by EOX (CC BY-NC-SA 4.0)" },
  plan: { tiles: ["https://tile.openstreetmap.org/{z}/{x}/{y}.png"], attribution: "© contributeurs OpenStreetMap" },
};

export function GlobeView() {
  const box = useRef<HTMLDivElement>(null);
  const map = useRef<MlMap | null>(null);
  const [on, setOn] = useState<Record<LayerId, boolean>>({ quakes: true, aircraft: false, military: false, emergency: true, ships: false, fires: false });
  const [counts, setCounts] = useState<Partial<Record<LayerId, string>>>({});
  const [errors, setErrors] = useState<Partial<Record<LayerId, string>>>({});
  const [base, setBase] = useState<keyof typeof BASEMAPS>("satellite");
  const [selected, setSelected] = useState<{ layer: LayerId; row: Row } | null>(null);
  const [ready, setReady] = useState(false);

  useEffect(() => {
    if (!box.current) return;
    const m = new maplibregl.Map({
      container: box.current, center: [2.35, 46.5], zoom: 1.6, attributionControl: { compact: true },
      style: {
        version: 8, projection: { type: "globe" },
        sources: { base: { type: "raster", tileSize: 256, ...BASEMAPS.satellite } },
        layers: [{ id: "base", type: "raster", source: "base" }],
        sky: { "atmosphere-blend": ["interpolate", ["linear"], ["zoom"], 0, 1, 5, 1, 7, 0] },
      },
    });
    m.addControl(new maplibregl.NavigationControl({ visualizePitch: true }), "top-right");
    m.addControl(new maplibregl.GlobeControl(), "top-right");
    m.addControl(new maplibregl.ScaleControl({ unit: "metric" }), "bottom-left");
    m.on("load", () => {
      (Object.keys(LAYERS) as LayerId[]).forEach((id) => {
        m.addSource(id, { type: "geojson", data: { type: "FeatureCollection", features: [] } });
        m.addLayer({ id, type: "circle", source: id, layout: { visibility: "none" }, paint: {
          "circle-color": LAYERS[id].color, "circle-opacity": 0.9, "circle-stroke-color": "#111214", "circle-stroke-width": 1,
          "circle-radius": id === "quakes" ? ["interpolate", ["linear"], ["coalesce", ["get", "mag"], 3], 2.5, 3, 7, 14] : id === "emergency" ? 7 : 3.5,
        } });
        m.on("click", id, (e) => {
          const f = e.features?.[0];
          if (f) setSelected({ layer: id, row: JSON.parse(f.properties.raw as string) });
        });
        m.on("mouseenter", id, () => (m.getCanvas().style.cursor = "pointer"));
        m.on("mouseleave", id, () => (m.getCanvas().style.cursor = ""));
      });
      setReady(true);
    });
    map.current = m;
    return () => m.remove();
  }, []);

  useEffect(() => {
    const m = map.current;
    if (!m || !ready) return;
    (m.getSource("base") as unknown as { setTiles: (t: string[]) => void }).setTiles(BASEMAPS[base].tiles);
  }, [base, ready]);

  async function load(id: LayerId) {
    const m = map.current;
    if (!m) return;
    const c = m.getCenter();
    setCounts((x) => ({ ...x, [id]: "…" }));
    try {
      const out = await rpc<{ items: Row[] }>("live", { tool: LAYERS[id].tool, ...LAYERS[id].params([c.lng, c.lat]) });
      const features = out.items.filter((r) => r.lat != null && r.lon != null).map((r) => ({
        type: "Feature" as const, geometry: { type: "Point" as const, coordinates: [Number(r.lon), Number(r.lat)] },
        properties: { mag: r.mag ?? null, raw: JSON.stringify(r) },
      }));
      (m.getSource(id) as GeoJSONSource).setData({ type: "FeatureCollection", features });
      setCounts((x) => ({ ...x, [id]: String(features.length) }));
    } catch (e) {
      setCounts((x) => ({ ...x, [id]: "erreur" }));
      setErrors((x) => ({ ...x, [id]: String(e) }));
    }
  }

  useEffect(() => {
    const m = map.current;
    if (!m || !ready) return;
    const timers: number[] = [];
    (Object.keys(LAYERS) as LayerId[]).forEach((id) => {
      m.setLayoutProperty(id, "visibility", on[id] ? "visible" : "none");
      if (!on[id]) return;
      load(id);
      const every = LAYERS[id].refresh;
      if (every) timers.push(window.setInterval(() => load(id), every * 1000));
    });
    return () => timers.forEach(clearInterval);
  }, [on, ready]);

  const sel = selected && LAYERS[selected.layer];
  return (
    <div className="globe">
      <div ref={box} className="globe-map" />
      <aside className="globe-panel">
        <h3>Couches</h3>
        {(Object.keys(LAYERS) as LayerId[]).map((id) => (
          <label key={id} className="globe-layer">
            <input type="checkbox" checked={on[id]} onChange={(e) => setOn({ ...on, [id]: e.target.checked })} />
            <span className="swatch" style={{ background: LAYERS[id].color }} />
            <span>{LAYERS[id].label}</span>
            <span className={`small ${counts[id] === "erreur" ? "error" : "muted"}`} title={errors[id] ?? ""}>{on[id] ? counts[id] ?? "" : ""}</span>
            {on[id] && LAYERS[id].local && <button className="link small" onClick={(e) => { e.preventDefault(); load(id); }}>ici</button>}
          </label>
        ))}
        <p className="muted small">Les couches marquées « ici » portent sur la zone au centre de la vue : déplacez le globe puis cliquez « ici ». Actualisation automatique pour le trafic.</p>
        <h3>Fond</h3>
        <div className="chips">
          {(Object.keys(BASEMAPS) as (keyof typeof BASEMAPS)[]).map((b) => <button key={b} className={`chip ${base === b ? "on" : ""}`} onClick={() => setBase(b)}>{b === "satellite" ? "Satellite" : "Plan"}</button>)}
        </div>
        {selected && sel && (
          <div className="globe-detail">
            <h3>Sélection</h3>
            <p>{sel.title(selected.row)}</p>
            <p className="muted small">{Number(selected.row.lat).toFixed(3)}, {Number(selected.row.lon).toFixed(3)}</p>
            {typeof selected.row.url === "string" && <a href={selected.row.url} target="_blank" rel="noreferrer">Source</a>}
            <button className="link" onClick={() => setSelected(null)}>Fermer</button>
          </div>
        )}
      </aside>
    </div>
  );
}
