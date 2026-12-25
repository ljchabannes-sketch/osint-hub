import { useEffect, useState } from "react";
import { activeCase, api, AuditEntry, Source, watch } from "./api";
import { AiView } from "./AiView";
import { SupportView } from "./SupportView";
import { WatchView } from "./WatchView";
import { ToolsView } from "./ToolsView";
import { GlobeView } from "./GlobeView";
import { ChatPanel } from "./ChatPanel";
import { listen } from "@tauri-apps/api/event";
import { SearchView } from "./Search";
import { Asker, askOk, askText, tell } from "./ask";
import { LIABILITY } from "./support";
import { BoardView, ExploreRequest } from "./Board";

type View = "search" | "board" | "watch" | "globe" | "tools" | "sources" | "ai" | "audit" | "support";

const LABELS: Record<View, string> = { search: "Recherche", board: "Carte d'enquête", watch: "Veille", globe: "Globe", tools: "Outils", sources: "Sources", ai: "IA et clés", audit: "Journal", support: "Soutien et responsabilité" };
const NAV: [string, View[]][] = [["Enquête", ["search", "board", "globe", "watch"]], ["Ressources", ["tools", "sources"]], ["Réglages", ["ai", "audit"]]];

export function App() {
  const [view, setView] = useState<View>("search");
  const [exploreReq, setExploreReq] = useState<ExploreRequest | null>(null);
  const [chatOpen, setChatOpen] = useState(() => localStorage.getItem("chatOpen") === "1");
  const [unread, setUnread] = useState(0);
  useEffect(() => { localStorage.setItem("chatOpen", chatOpen ? "1" : "0"); }, [chatOpen]);
  useEffect(() => {
    watch.alerts(true).then((a) => setUnread(a.unread)).catch(() => {});
    let off: (() => void) | undefined;
    listen("watch:alert", () => setUnread((n) => n + 1)).then((f) => (off = f)).catch(() => {});
    return () => off?.();
  }, []);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") { e.preventDefault(); setView("search"); } };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  useEffect(() => {  // une seule fois, au premier lancement
    if (localStorage.getItem("liability") === "1") return;
    const t = setTimeout(() => tell("Usage et responsabilité", LIABILITY).then((v) => { if (v !== null) localStorage.setItem("liability", "1"); }), 300);
    return () => clearTimeout(t);
  }, []);
  const [focus, setFocus] = useState<{ id: string } | null>(null);
  const showNode = (id: string) => { setFocus({ id }); setView("board"); };
  // Ces pages restent en mémoire une fois ouvertes : changer d'onglet n'interrompt ni n'efface un travail en cours.
  const [opened, setOpened] = useState<View[]>([]);
  useEffect(() => { if ((view === "board" || view === "tools") && !opened.includes(view)) setOpened([...opened, view]); }, [view]);
  const [working, setWorking] = useState({ board: false, chat: false });
  const explore = (r: ExploreRequest) => { setExploreReq(r); setView("board"); };
  const openCase = (id: string) => { activeCase.set(id); setView("board"); };
  return (
    <div className="shell">
      <nav>
        <div className="brand"><span className="mark" aria-hidden>OH</span><span>OSINT Hub</span></div>
        {NAV.map(([group, items]) => (
          <div key={group} className="navgroup">
            <div className="navlabel">{group}</div>
            {items.map((v) => (
              <button key={v} className={view === v ? "active" : ""} onClick={() => { setView(v); if (v === "watch") setUnread(0); }}>
                <span>{LABELS[v]}</span>
                {v === "board" && working.board && <span className="work" role="status">en cours</span>}
                {v === "watch" && unread > 0 && <span className="count">{unread}</span>}
              </button>
            ))}
          </div>
        ))}
        <span className="spacer" />
        <button className={`navassist ${chatOpen ? "active" : ""}`} onClick={() => setChatOpen(!chatOpen)}>Assistant {working.chat ? "· travaille…" : chatOpen ? "·  ouvert" : ""}</button>
        <button className={`navfoot ${view === "support" ? "active" : ""}`} onClick={() => setView("support")}>Soutien et responsabilité</button>
      </nav>
      <main className={view === "board" || view === "globe" ? "full" : ""}>
        <div style={{ display: view === "search" ? undefined : "none" }}><SearchView visible={view === "search"} onExplore={explore} onOpenCase={openCase} /></div>
        {(view === "board" || opened.includes("board")) && (
          <div style={{ display: view === "board" ? "contents" : "none" }}>
            <BoardView visible={view === "board"} request={exploreReq} onConsumed={() => setExploreReq(null)} focus={focus} onBusy={(b) => setWorking((w) => ({ ...w, board: b }))} />
          </div>
        )}
        {(view === "tools" || opened.includes("tools")) && <div style={{ display: view === "tools" ? undefined : "none" }}><ToolsView /></div>}
        {view === "search" || view === "board" || view === "tools" ? null : view === "watch" ? <WatchView onOpenCase={openCase} /> : view === "globe" ? <GlobeView /> : view === "sources" ? <SourcesView /> : view === "ai" ? <AiView /> : view === "support" ? <SupportView /> : <AuditView />}</main>
      <ChatPanel open={chatOpen} onBusy={(b) => setWorking((w) => ({ ...w, chat: b }))} onNode={showNode} onExplore={explore} onClose={() => setChatOpen(false)} />
      <Asker />
    </div>
  );
}

function SourcesView() {
  const [sources, setSources] = useState<Source[]>([]);
  const reload = () => api.sources().then(setSources);
  useEffect(() => { reload(); }, []);
  async function addKey(name: string) {
    const v = await askText(`Clé API pour ${name}`, "", { text: "Elle est enregistrée dans le trousseau du système.", ok: "Enregistrer", secret: true });
    if (v) await api.setSecret(name, v);
  }
  return (
    <>
    <table>
      <thead><tr><th>Source</th><th>Fiabilité</th><th>Licence</th><th>Quota</th><th>Statut</th><th /></tr></thead>
      <tbody>
        {sources.map((s) => (
          <tr key={s.name}>
            <td><a href={s.homepage} target="_blank" rel="noreferrer">{s.label}</a></td>
            <td>{s.reliability}</td><td>{s.license}</td><td>{s.quota}</td>
            <td title={s.status.last_error ?? ""}>{s.status.ok === null ? <span className="muted">non testée</span> : s.status.ok ? <span className="state ok">opérationnelle</span> : <span className="state ko">erreur : {s.status.last_error ?? ""}</span>}</td>
            <td>
              <button onClick={async () => { await api.checkSource(s.name); reload(); }}>Tester</button>
              {s.requires_key && <button onClick={() => addKey(s.name)}>Clé…</button>}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
    </>
  );
}

function AuditView() {
  const [log, setLog] = useState<AuditEntry[]>([]);
  const [stats, setStats] = useState<{ items: number; retention_days: number } | null>(null);
  const reload = () => { api.audit().then(setLog); api.stats().then(setStats); };
  useEffect(reload, []);
  function exportJson() {
    const url = URL.createObjectURL(new Blob([JSON.stringify(log, null, 2)], { type: "application/json" }));
    Object.assign(document.createElement("a"), { href: url, download: "osint-hub-audit.json" }).click();
  }
  return (
    <>
      <div className="filters">
        <span>{stats?.items ?? 0} éléments indexés · rétention</span>
        <input className="small" type="number" min={1} defaultValue={stats?.retention_days ?? 90}
          onBlur={(e) => api.setRetention(Number(e.target.value)).then(reload)} /> jours
        <button onClick={exportJson}>Exporter</button>
        <button onClick={async () => { if (await askOk("Effacer le journal ?", "L'historique des recherches est effacé de cet ordinateur.", "Effacer")) api.clearAudit().then(reload); }}>Effacer le journal</button>
        <button onClick={async () => { if (await askOk("Supprimer toutes les données locales ?", "Index, journal, dossiers (corbeille comprise), mémoire et veilles. C'est irréversible.", "Tout supprimer")) { await api.wipe(); localStorage.removeItem("activeCase"); location.reload(); } }}>Tout supprimer</button>
      </div>
      <table>
        <thead><tr><th>Date</th><th>Action</th><th>Requête</th><th>Sources</th><th>Résultats</th><th>Issue</th></tr></thead>
        <tbody>{log.map((e) => (
          <tr key={e.id}><td>{e.ts}</td><td>{e.action}</td><td>{e.query}</td><td>{e.sources.join(", ")}</td><td>{e.result_count}</td><td>{e.outcome}</td></tr>
        ))}</tbody>
      </table>
    </>
  );
}
