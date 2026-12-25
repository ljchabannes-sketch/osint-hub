import {
  addEdge, Background, Controls, Edge, Handle, MarkerType, MiniMap, Node, NodeProps, Position, ReactFlow,
  ReactFlowProvider, SelectionMode, useEdgesState, useNodesState, useReactFlow, Connection,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { listen } from "@tauri-apps/api/event";
import { activeCase, cancelJob, links, CaseDiff, CaseSummary, cases, explore, ExploreProgress, GEdge, GNode } from "./api";

import { askPick, askText } from "./ask";
import { CasesPanel } from "./Cases";
import { tidy } from "./layout";
import { RichText } from "./RichText";

export type ExploreRequest = { question: string; depth: number; maxNodes: number };

const TYPE: Record<string, { label: string; color: string; icon: string }> = {
  organization: { label: "Organisation", color: "#6b8fd6", icon: "ORG" },
  domain: { label: "Domaine", color: "#5a9a78", icon: "DOM" },
  contract: { label: "Marché public", color: "#b8935a", icon: "MP" },
  event: { label: "Actualité", color: "#8f7fb8", icon: "ACT" },
  sanction: { label: "Sanction", color: "#c06a5a", icon: "SAN" },
  document: { label: "Document", color: "#7f9aa8", icon: "DOC" },
  vulnerability: { label: "Vulnérabilité", color: "#b8606f", icon: "CVE" },
  archive: { label: "Archive web", color: "#8a7f6a", icon: "ARC" },
  topic: { label: "Sujet", color: "#8b8f96", icon: "SUJ" },
  person: { label: "Responsable public", color: "#4fa3a8", icon: "PERS" },
  account: { label: "Réseau social", color: "#b57aa5", icon: "RES" },
  note: { label: "Note", color: "#b7a76a", icon: "NOTE" },
};
const REL: Record<string, string> = { official: "officiel", community: "communautaire", unverified: "non vérifié" };
const ORIGIN: Record<string, string> = { source: "établi par la source", suggested: "correspondance à vérifier", manual: "ajout manuel" };

type NData = GNode & { pivoting?: boolean };

function EntityNode({ data, selected }: NodeProps<Node<NData>>) {
  const t = TYPE[data.type] ?? TYPE.topic;
  return (
    <div className={`gnode ${selected ? "sel" : ""}`} style={{ borderColor: t.color }}>
      <Handle type="target" position={Position.Left} />
      <div className="gtype" style={{ color: t.color }}><span className="code">{t.icon}</span> {t.label}{data.pivoting ? " · …" : ""}</div>
      <div className="glabel">{data.label}</div>
      {data.source && data.source !== "manual" && <div className="gsrc">{data.source}{data.date ? ` · ${data.date.slice(0, 10)}` : ""}</div>}
      {data.note && <div className="gnote" title="Note">N</div>}
      {(data as NData & { is_new?: boolean }).is_new && <div className="gnew">nouveau</div>}
      <Handle type="source" position={Position.Right} />
    </div>
  );
}
const nodeTypes = { entity: EntityNode };

const toFlowNode = (n: GNode): Node<NData> => ({ id: n.id, type: "entity", position: { x: n.x, y: n.y }, data: n });
const toFlowEdge = (e: GEdge): Edge => ({
  id: e.id, source: e.source, target: e.target, label: e.label, data: e as unknown as Record<string, unknown>,
  markerEnd: { type: MarkerType.ArrowClosed },
  style: e.origin === "suggested" ? { strokeDasharray: "6 4" } : e.origin === "manual" ? { stroke: "#b7a76a" } : undefined,
});
const fromFlow = (nodes: Node<NData>[], edges: Edge[]) => ({
  nodes: nodes.map(({ position, data }) => ({ ...data, pivoting: undefined, x: position.x, y: position.y })) as GNode[],
  edges: edges.map((e) => ({ ...(e.data as unknown as GEdge), label: String(e.label ?? "") })),
});

const PENDING = "…";
type Focus = { id: string } | null;
export function BoardView(props: { visible: boolean; onBusy: (b: boolean) => void; request: ExploreRequest | null; onConsumed: () => void; focus: Focus }) {
  return <ReactFlowProvider><Board {...props} /></ReactFlowProvider>;
}

function Board({ visible, onBusy, request, onConsumed, focus }: { visible: boolean; onBusy: (b: boolean) => void; request: ExploreRequest | null; onConsumed: () => void; focus: Focus }) {
  const [summary, setSummary] = useState<string | null>(null);
  const [diff, setDiff] = useState<CaseDiff | null>(null);
  const [showSummary, setShowSummary] = useState(true);
  const [log, setLog] = useState<string[]>([]);
  const [exploring, setExploring] = useState(false);
  const [linking, setLinking] = useState(false);
  const [aiName, setAiName] = useState<string | null>(null);
  const [list, setList] = useState<CaseSummary[]>([]);
  const [caseId, setCaseId] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [nodes, setNodes, onNodesChange] = useNodesState<Node<NData>>([]);
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>([]);
  const [selNode, setSelNode] = useState<string | null>(null);
  const [selEdge, setSelEdge] = useState<string | null>(null);
  const [menu, setMenu] = useState<{ x: number; y: number; node: GNode; pivots: { id: string; label: string }[] } | null>(null);
  const [msg, setMsg] = useState<{ text: string; label?: string; run?: () => void } | null>(null);
  const msgTimer = useRef(0);
  const stage = useRef<HTMLDivElement>(null);
  const loaded = useRef(false);
  const left = useRef(0);      // nombre d'entités au moment où l'on a quitté la page
  const cur = useRef("");      // dossier affiché ; PENDING tant que l'exploration n'a pas créé le sien
  const running = useRef("");  // dossier que le moteur est en train de remplir : l'interface n'y écrit pas
  const flow = useReactFlow();
  const [panel, setPanel] = useState<"review" | "time" | null>(null);
  const [find, setFind] = useState("");
  const [off, setOff] = useState<string[]>([]); // types masqués
  const [boxing, setBoxing] = useState(false);   // glisser dessine un cadre de sélection au lieu de déplacer la carte
  const [job, setJob] = useState("");
  const [showCases, setShowCases] = useState(() => (localStorage.getItem("show-cases") ?? (window.innerWidth >= 1200 ? "1" : "0")) === "1");
  useEffect(() => { localStorage.setItem("show-cases", showCases ? "1" : "0"); }, [showCases]);

  // --- sauvegarde et annulation ---
  type Graph = ReturnType<typeof fromFlow>;
  const dirty = useRef<{ id: string; g: Graph; name: string } | null>(null);
  const saved = useRef("");                 // dernier état enregistré (JSON)
  const past = useRef<string[]>([]);        // états précédents, pour Ctrl+Z
  const future = useRef<string[]>([]);      // états annulés, pour Ctrl+Maj+Z
  const [can, setCan] = useState({ undo: false, redo: false });
  const syncCan = () => setCan({ undo: past.current.length > 0, redo: future.current.length > 0 });
  const flush = async (undoing = false) => {
    const d = dirty.current;
    dirty.current = null;
    if (!d) return;
    const now = JSON.stringify({ ...d.g, name: d.name });
    if (now === saved.current) return;
    if (saved.current && !undoing) { past.current = [...past.current.slice(-49), saved.current]; future.current = []; syncCan(); }
    saved.current = now;
    await cases.save(d.id, d.g.nodes, d.g.edges, d.name);
  };
  useEffect(() => () => { flush(); }, []); // en quittant la page, rien n'est perdu
  async function travel(back: boolean) {
    if (!caseId || caseId === running.current) return;
    await flush();
    const prev = (back ? past : future).current.pop();
    if (prev) (back ? future : past).current.push(saved.current);
    syncCan();
    if (!prev) return;
    const g = JSON.parse(prev) as Graph & { name: string };
    loaded.current = false;
    setNodes(g.nodes.map(toFlowNode)); setEdges(g.edges.map(toFlowEdge)); setName(g.name); setSelNode(null); setSelEdge(null);
    dirty.current = { id: caseId, g, name: g.name };
    await flush(true);
    setTimeout(() => (loaded.current = true), 0);
    refreshList();
  }

  const refreshList = () => cases.list().then(setList);

  async function open(id: string, keep = true) {
    const before = cur.current;
    if (keep) await flush(); else dirty.current = null; // le moteur vient de modifier ce dossier : sa version fait foi
    loaded.current = false;
    const c = await cases.get(id);
    cur.current = id;
    activeCase.set(id);
    setCaseId(id); setName(c.name);
    setNodes(c.nodes.map(toFlowNode)); setEdges(c.edges.map(toFlowEdge)); setSummary(c.summary ?? null); setDiff(c.diff ?? null);
    setSelNode(null); setSelEdge(null);
    if (id !== before) {
      past.current = []; future.current = []; syncCan();
      if (c.nodes.length) setTimeout(() => flow.fitView({ maxZoom: 1.2 }), 80);
    }
    saved.current = JSON.stringify({ ...fromFlow(c.nodes.map(toFlowNode), c.edges.map(toFlowEdge)), name: c.name });
    if (id !== running.current) setTimeout(() => (loaded.current = true), 0);
  }

  // La page reste montée quand on change d'onglet : au retour, on ne recharge que si le dossier a changé ailleurs.
  useEffect(() => { onBusy(exploring || linking); });
  useEffect(() => {
    if (!visible) { left.current = nodes.length; flush().catch(() => {}); return; }
    explore.aiStatus().then((s) => setAiName(s.provider)).catch(() => {});
    if (nodes.length !== left.current) setTimeout(() => flow.fitView({ maxZoom: 1.2 }), 80); // elle s'est remplie pendant qu'elle était masquée
    if (request) {
      onConsumed();
      if (running.current) flash("Une exploration est déjà en cours : attendez sa fin ou arrêtez-la."); else runExplore(request);
      return;
    }
    if (cur.current === PENDING) return;
    (async () => {
      const wanted = activeCase.get(), id = await activeCase.ensure();
      if (wanted && wanted !== id) flash("Ce dossier n'est plus dans la liste : il est dans la corbeille ou a été effacé.");
      if (id === cur.current) {
        await flush();
        const c = await cases.get(id);
        const same = JSON.stringify({ ...fromFlow(c.nodes.map(toFlowNode), c.edges.map(toFlowEdge)), name: c.name }) === saved.current;
        if (!same && !running.current) await open(id);
      } else await open(id);
      refreshList();
    })().catch((x) => flash(String(x)));
  }, [visible, request]);

  /** Exploration automatique : la carte se remplit au fil des événements du moteur. */
  async function runExplore(r: ExploreRequest) {
    await flush();
    cur.current = running.current = PENDING;
    loaded.current = false; // pas de sauvegarde côté interface pendant que le moteur écrit le dossier
    setExploring(true); setLog([`Exploration de « ${r.question} »…`]); setSummary(null);
    setNodes([]); setEdges([]); setSelNode(null); setSelEdge(null); setName(`Exploration : ${r.question}`);
    const stream_id = crypto.randomUUID();
    let current = "";
    setJob(stream_id);
    let unlisten = () => {};
    try {
      unlisten = await listen<ExploreProgress>("explore:progress", ({ payload: p }) => {
        if (p.stream_id !== stream_id) return;
        current = running.current = p.case_id;
        setLog((l) => [...l, p.message]);
        if (cur.current === PENDING) { cur.current = p.case_id; activeCase.set(p.case_id); setCaseId(p.case_id); }
        if (cur.current !== p.case_id) return; // un autre dossier est affiché : on n'y mélange rien
        if (p.nodes.length) setNodes((ns) => { const have = new Set(ns.map((n) => n.id)); return [...ns, ...p.nodes.filter((n) => !have.has(n.id)).map(toFlowNode)]; });
        if (p.edges.length) setEdges((es) => { const have = new Set(es.map((e) => e.id)); return [...es, ...p.edges.filter((e) => !have.has(e.id)).map(toFlowEdge)]; });
      });
    } catch { /* sans événements : on aura le résultat final */ }
    try {
      const out = await explore.run(r.question, stream_id, r.depth, r.maxNodes);
      running.current = "";
      const watching = cur.current === PENDING || cur.current === current;
      if (out.cancelled) { if (current && watching) await open(current); setLog((l) => [...l, "Exploration arrêtée. Les étapes déjà terminées sont conservées."]); return; }
      if (out.refused) { setLog((l) => [...l, `Hors périmètre : ${out.refused!.reason} Alternative : ${out.refused!.alternative}`]); return; }
      if (out.case && !watching) { flash(`Exploration terminée : « ${out.case.name} » est dans vos dossiers.`); return; }
      if (out.case) { await open(out.case.id); setShowSummary(true); }
    } catch (e) {
      setLog((l) => [...l, `Erreur : ${e}`]);
    } finally {
      running.current = "";
      if (cur.current === PENDING) await activeCase.ensure().then((id) => open(id)).catch(() => {}); // refus ou panne avant la création du dossier
      unlisten(); setExploring(false); setJob(""); refreshList();
    }
  }

  // sauvegarde automatique, différée
  useEffect(() => {
    if (!caseId || !loaded.current || caseId === running.current) return;
    dirty.current = { id: caseId, g: fromFlow(nodes, edges), name };
    const t = setTimeout(() => { flush().then(refreshList).catch((x) => flash(`Sauvegarde impossible : ${x}`)); }, 600);
    return () => clearTimeout(t);
  }, [nodes, edges, name, caseId]);

  function flash(text: string, label?: string, run?: () => void) {
    clearTimeout(msgTimer.current);
    setMsg({ text, label, run });
    msgTimer.current = window.setTimeout(() => setMsg(null), run ? 10000 : 5000);
  }
  async function findLinks() {
    if (!caseId) return;
    await flush();
    setLinking(true); flash("Recherche de liens : lecture des pages publiques des entités (robots.txt respecté)…");
    try {
      const r = await links.find(caseId);
      if (cur.current === caseId) await open(caseId);
      flash(`${r.edges.length} lien(s) trouvé(s) entre sources, en pointillés : à vérifier dans l'inspecteur.${r.ai ? "" : " (sans IA : indices bruts)"}`);
    } catch (x) { flash(String(x)); } finally { setLinking(false); }
  }
  useEffect(() => {
    const h = (e: Event) => { const id = (e as CustomEvent).detail; if (id === caseId && id !== running.current) open(id, false); };
    window.addEventListener("case-changed", h);
    return () => window.removeEventListener("case-changed", h);
  }, [caseId]);

  useEffect(() => {
    const h = (e: KeyboardEvent) => {
      if (!visible || document.querySelector("dialog[open]")) return;
      const typing = !!(e.target as HTMLElement).closest?.("input, textarea, select");
      const key = e.key.toLowerCase(), mod = e.ctrlKey || e.metaKey;
      if (key === "escape") { setMenu(null); setPanel(null); setBoxing(false); setSelNode(null); setSelEdge(null); if (find) setFind(""); }
      else if (mod && key === "f" && nodes.length) { e.preventDefault(); findBox.current?.focus(); }
      else if (mod && !typing && (key === "z" || key === "y")) { e.preventDefault(); travel(key === "z" && !e.shiftKey); }
    };
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  });

  const findBox = useRef<HTMLInputElement>(null);

  const onConnect = useCallback(async (c: Connection) => {
    const label = await askText("Nature du lien", "lié à", { text: "Par exemple : filiale de, attributaire de, héberge." });
    if (label === null) return;
    const e: GEdge = { id: `m-${crypto.randomUUID().slice(0, 8)}`, source: c.source!, target: c.target!, label, origin: "manual", note: "" };
    setEdges((es) => addEdge(toFlowEdge(e), es));
  }, [setEdges]);

  async function openMenu(ev: React.MouseEvent, n: Node<NData>) {
    ev.preventDefault();
    const node = { ...n.data, x: n.position.x, y: n.position.y };
    const pivots = await cases.pivots(node), height = 80 + 34 * (pivots.length + 1);
    setMenu({ x: Math.min(ev.clientX, window.innerWidth - 280), y: Math.max(8, Math.min(ev.clientY, window.innerHeight - height)), node, pivots });
  }

  async function runPivot(node: GNode, pivotId: string, label: string) {
    setMenu(null);
    setNodes((ns) => ns.map((n) => (n.id === node.id ? { ...n, data: { ...n.data, pivoting: true } } : n)));
    try {
      const out = await cases.pivot(node, pivotId);
      if (out.refused) return flash(`Hors périmètre : ${out.refused.reason}`);
      const have = new Set(nodes.map((n) => n.id));
      const fresh = out.nodes.filter((n) => !have.has(n.id));
      setNodes((ns) => [...ns, ...fresh.map(toFlowNode)]);
      setEdges((es) => {
        const ids = new Set(es.map((e) => e.id));
        return [...es, ...out.edges.filter((e) => !ids.has(e.id)).map(toFlowEdge)];
      });
      flash(`${label} : ${out.nodes.length} résultat(s), ${fresh.length} nouveau(x) nœud(s).`);
    } catch (e) {
      flash(String(e));
    } finally {
      setNodes((ns) => ns.map((n) => (n.id === node.id ? { ...n, data: { ...n.data, pivoting: false } } : n)));
    }
  }

  async function addManual(type: string) {
    const label = await askText(type === "note" ? "Texte de la note" : `Nom (${TYPE[type].label})`, "", { ok: "Ajouter" });
    if (!label) return;
    const r = stage.current!.getBoundingClientRect(), gap = () => Math.random() * 80 - 40; // au milieu de ce que l'on voit
    const at = flow.screenToFlowPosition({ x: r.left + r.width / 2, y: r.top + r.height / 2 });
    const n: GNode = {
      id: `manual:${crypto.randomUUID().slice(0, 8)}`, type, label, source: "manual", source_id: "", url: "",
      snippet: "", date: null, country: null, reliability: "unverified", collected_at: new Date().toISOString(),
      note: "", x: at.x - 80 + gap(), y: at.y - 30 + gap(),
    };
    setNodes((ns) => [...ns, toFlowNode(n)]);
  }

  async function newCase() {
    const n = await askText("Nouveau dossier", "Nouvelle enquête", { ok: "Créer" });
    if (!n) return;
    const c = await cases.create(n);
    await open(c.id);
    refreshList();
  }

  /** Met des dossiers à la corbeille ; « Annuler » les remet en place. */
  async function removeCases(ids: string[]) {
    const ok = ids.filter((id) => id !== running.current);
    if (!ok.length) return flash("Ce dossier est en cours d'exploration : arrêtez-la d'abord.");
    await flush();
    const was = ok.includes(cur.current) ? cur.current : "";
    const label = ok.length > 1 ? `${ok.length} dossiers` : `« ${list.find((c) => c.id === ok[0])?.name ?? name} »`;
    await cases.trash(ok);
    if (was) await open(await activeCase.ensure());
    await refreshList();
    flash(`${label} dans la corbeille.`, "Annuler", async () => {
      try { await cases.restore(ok); if (was) await open(was); await refreshList(); setMsg(null); } catch (x) { flash(String(x)); }
    });
  }
  async function renameCase(id: string, n: string) {
    await cases.rename(id, n);
    if (id === cur.current) { setName(n); activeCase.set(id); } // l'assistant affiche aussi ce nom
    await refreshList();
  }
  async function duplicateCase(id: string) {
    await flush();
    await open((await cases.duplicate(id)).id);
    await refreshList();
  }

  // --- plusieurs entités à la fois ---
  const picked = nodes.filter((n) => n.selected);
  function dropNodes(ids: string[]) {
    setNodes((ns) => ns.filter((n) => !ids.includes(n.id)));
    setEdges((es) => es.filter((e) => !ids.includes(e.source) && !ids.includes(e.target)));
    setSelNode(null); setMenu(null);
    flash(`${ids.length} entité(s) retirée(s). Ctrl+Z pour annuler.`);
  }
  async function copyNodes() {
    const g = fromFlow(picked, edges.filter((e) => picked.some((n) => n.id === e.source) && picked.some((n) => n.id === e.target)));
    const to = await askPick(`Copier ${picked.length} entités vers`, [["", "+ Nouveau dossier"], ...list.filter((c) => c.id !== caseId && c.id !== running.current).map((c): [string, string] => [c.id, c.name])]);
    if (to === null) return;
    const n = to ? null : await askText("Nouveau dossier", "Nouvelle enquête", { ok: "Créer et copier" });
    if (!to && !n) return;
    try {
      const c = await cases.merge(to || (await cases.create(n!)).id, g.nodes, g.edges);
      await refreshList();
      flash(`Copié dans « ${c.name} ».`, "Ouvrir", () => { open(c.id).catch((x) => flash(String(x))); });
    } catch (x) { flash(String(x)); }
  }

  async function exportAs(fmt: "html" | "md" | "json") {
    if (!caseId) return;
    try { await flush(); flash(`Enregistré : ${await cases.exportFile(caseId, fmt)}`); } catch (x) { flash(String(x)); }
  }
  async function importFile(f: File | undefined) {
    if (!f) return;
    try { const c = await cases.importJson(await f.text()); await open(c.id); refreshList(); flash(`Dossier importé : ${c.nodes.length} entités.`); } catch (x) { flash(`Import impossible : ${x}`); }
  }

  // --- se repérer dans la carte ---
  const words = find.toLowerCase().split(/\s+/).filter(Boolean);
  const hits = useMemo(() => new Set(words.length ? nodes.filter((n) => words.every((w) => `${n.data.label} ${n.data.snippet} ${n.data.note}`.toLowerCase().includes(w))).map((n) => n.id) : []), [find, nodes]);
  const view = useMemo(() => nodes.map((n) => ({ ...n, hidden: off.includes(n.data.type), className: words.length && !hits.has(n.id) ? "dim" : "" })), [nodes, off, hits, find]);
  const typesHere = useMemo(() => Object.entries(nodes.reduce<Record<string, number>>((m, n) => ({ ...m, [n.data.type]: (m[n.data.type] ?? 0) + 1 }), {})), [nodes]);
  const toCheck = edges.filter((e) => (e.data as unknown as GEdge).origin === "suggested");
  const dated = useMemo(() => nodes.filter((n) => n.data.date).sort((a, b) => b.data.date!.localeCompare(a.data.date!)), [nodes]);
  const labelOf = (id: string) => nodes.find((n) => n.id === id)?.data.label ?? id;
  function show(ids: string[]) { flow.fitView({ nodes: ids.map((id) => ({ id })), duration: 400, maxZoom: 1.2, padding: 0.4 }); }
  function goNode(id: string) { setOff([]); setSelNode(id); setSelEdge(null); show([id]); }
  function goEdge(e: Edge) { setOff([]); setSelEdge(e.id); setSelNode(null); show([e.source, e.target]); }
  function accept(id: string) { setEdges((es) => es.map((e) => (e.id === id ? toFlowEdge({ ...(e.data as unknown as GEdge), label: String(e.label ?? ""), origin: "manual" }) : e))); }
  function reject(id: string) { setEdges((es) => es.filter((e) => e.id !== id)); if (selEdge === id) setSelEdge(null); }
  function arrange() {
    const g = fromFlow(nodes, edges), at = tidy(g.nodes, g.edges);
    setNodes((ns) => ns.map((n) => ({ ...n, position: at.get(n.id) ?? n.position })));
    setTimeout(() => flow.fitView({ duration: 400 }), 50);
  }
  // entité citée par l'assistant : on la montre dès que la carte est chargée
  const shown = useRef<Focus>(null);
  useEffect(() => {
    if (!focus || shown.current === focus || !nodes.some((n) => n.id === focus.id)) return;
    shown.current = focus;
    setTimeout(() => goNode(focus.id), 150);
  }, [focus, nodes]);

  const node = nodes.find((n) => n.id === selNode)?.data;
  const edge = edges.find((e) => e.id === selEdge);
  const patchNode = (p: Partial<GNode>) => setNodes((ns) => ns.map((n) => (n.id === selNode ? { ...n, data: { ...n.data, ...p } } : n)));
  const patchEdge = (p: Partial<GEdge>) => setEdges((es) => es.map((e) => (e.id === selEdge
    ? { ...e, label: p.label ?? e.label, data: { ...e.data, ...p } } : e)));

  return (
    <div className="board">
      {showCases && <CasesPanel list={list} current={caseId} busy={exploring ? running.current : ""} onError={flash} onNew={newCase} onImport={importFile}
        onOpen={(id) => { open(id).catch((x) => flash(String(x))); }} onRemove={removeCases} onRename={renameCase} onDuplicate={duplicateCase} onChange={refreshList} />}

      <div className="canvas">
        <div className="btoolbar">
          <button aria-pressed={showCases} onClick={() => setShowCases(!showCases)}>Dossiers</button>
          <input className="title" value={name} onChange={(e) => setName(e.target.value)} />
          <span className="muted">Ajouter :</span>
          {["organization", "domain", "topic", "note"].map((t) => (
            <button key={t} onClick={() => addManual(t)}>+ {TYPE[t].label}</button>
          ))}
          <span className="spacer" />
          <span className="muted" title="Fournisseur utilisé pour le tri des pistes et la synthèse">IA : {aiName ?? "aucune"}</span>
          {summary && <button onClick={() => setShowSummary(!showSummary)}>Synthèse</button>}
          <button disabled={linking || !caseId} onClick={findLinks} title="Compare les entités entre sources et lit leurs pages web publiques">{linking ? "Liens…" : "Trouver des liens"}</button>
          <button disabled={!can.undo} onClick={() => travel(true)} title="Annuler la dernière modification (Ctrl+Z)">Annuler</button>
          {can.redo && <button onClick={() => travel(false)} title="Refaire ce qui vient d'être annulé (Ctrl+Maj+Z)">Rétablir</button>}
          <button disabled={nodes.length < 2} onClick={arrange} title="Range les entités en cercles autour de la plus reliée">Ranger</button>
          <select aria-label="Exporter le dossier" value="" onChange={(e) => exportAs(e.target.value as "html" | "md" | "json")}>
            <option value="" disabled>Exporter…</option>
            <option value="html">Rapport à lire ou imprimer (HTML)</option>
            <option value="md">Texte (Markdown)</option>
            <option value="json">Dossier complet, réimportable (JSON)</option>
          </select>
          <button disabled={!caseId || exploring} title="Mettre ce dossier à la corbeille" onClick={() => { removeCases([caseId!]).catch((x) => flash(String(x))); }}>Supprimer</button>
        </div>
        {nodes.length > 0 && (
          <div className="btoolbar sub">
            <button aria-pressed={boxing} title="Dessiner un cadre pour choisir plusieurs entités (ou Maj + glisser)" onClick={() => setBoxing(!boxing)}>Sélection</button>
            <button aria-pressed={panel === "time"} disabled={!dated.length} onClick={() => setPanel(panel === "time" ? null : "time")}>Chronologie</button>
            <button aria-pressed={panel === "review"} disabled={!toCheck.length && panel !== "review"} onClick={() => setPanel(panel === "review" ? null : "review")}>À vérifier · {toCheck.length}</button>
            <input ref={findBox} title="Ctrl+F" aria-label="Trouver une entité" placeholder="Trouver dans la carte…" value={find} onChange={(e) => setFind(e.target.value)}
              onKeyDown={(e) => { if (e.key === "Enter" && hits.size) { setOff([]); show([...hits]); } }} />
            {words.length > 0 && <span className="muted">{hits.size} trouvée(s)</span>}
            {typesHere.map(([t, n]) => (
              <button key={t} className={`chip ${off.includes(t) ? "" : "on"}`} aria-pressed={!off.includes(t)} title="Afficher ou masquer ce type"
                onClick={() => setOff(off.includes(t) ? off.filter((x) => x !== t) : [...off, t])}>{TYPE[t]?.label ?? t} · {n}</button>
            ))}
          </div>
        )}
        <div className="stage" ref={stage}>
        {picked.length > 1 && (
          <div className="pickbar">
            <b>{picked.length} entités</b>
            <button onClick={copyNodes}>Copier vers…</button>
            <button className="danger" onClick={() => dropNodes(picked.map((n) => n.id))}>Retirer</button>
            <button className="link" onClick={() => setNodes((ns) => ns.map((n) => ({ ...n, selected: false })))}>Désélectionner</button>
          </div>
        )}
        {panel && (
          <div className="sidepanel">
            <div className="summary-head"><b>{panel === "review" ? `Liens à vérifier (${toCheck.length})` : "Chronologie"}</b><button className="link" onClick={() => setPanel(null)}>Fermer</button></div>
            {panel === "review" && toCheck.map((e) => (
              <div key={e.id} className="check">
                <button className="link" onClick={() => goEdge(e)}>{labelOf(e.source)} → {labelOf(e.target)}</button>
                <div>{String(e.label ?? "")}</div>
                {(e.data as unknown as GEdge).note && <div className="muted">{(e.data as unknown as GEdge).note}</div>}
                <div className="row"><button onClick={() => accept(e.id)}>Valider</button><button className="danger" onClick={() => reject(e.id)}>Rejeter</button></div>
              </div>
            ))}
            {panel === "review" && toCheck.length === 0 && <p className="muted">Tout est vérifié.</p>}
            {panel === "time" && dated.map((n) => (
              <button key={n.id} className="when" onClick={() => goNode(n.id)}><time>{n.data.date!.slice(0, 10)}</time><span>{n.data.label}<small>{TYPE[n.data.type]?.label ?? n.data.type}</small></span></button>
            ))}
          </div>
        )}
        {msg && <div className="toast" role="status">{msg.text}{msg.run && <button className="link" onClick={msg.run}>{msg.label}</button>}</div>}
        {(exploring || (log.length > 0 && !summary)) && (
          <div className="explog">
            <b>{exploring ? "Exploration en cours…" : "Exploration"}</b> <span className="muted">{nodes.length} entités · {edges.length} liens</span>
            {log.slice(-6).map((l, k) => <div key={k}>{l}</div>)}
            {job && <button onClick={() => cancelJob(job)}>Arrêter l'exploration</button>}
          </div>
        )}
        {summary && showSummary && (
          <div className="summary">
            <div className="summary-head"><b>Synthèse</b><button className="link" onClick={() => setShowSummary(false)}>Fermer</button></div>
            {diff && (
              <div className="diff">
                <b>Évolution depuis le {diff.previous_date}</b>
                <div>+ {diff.new.length} nouvelles · − {diff.gone.length} absentes · {diff.kept} retrouvées</div>
                {diff.new.length > 0 && <div className="muted">Nouvelles : {diff.new.slice(0, 12).join(", ")}{diff.new.length > 12 ? "…" : ""}</div>}
                {diff.gone.length > 0 && <div className="muted">Absentes : {diff.gone.slice(0, 12).join(", ")}{diff.gone.length > 12 ? "…" : ""}</div>}
                <button className="link" onClick={() => { open(diff.previous_case_id).catch(() => flash("Cette ancienne carte a été effacée.")); }}>Ouvrir la carte du {diff.previous_date}</button>
              </div>
            )}
            <RichText text={summary} />
          </div>
        )}
        {nodes.length === 0 && !exploring && (
          <div className="hint">
            Carte vide. Depuis <b>Recherche</b>, cliquez « Ajouter à la carte » sur un résultat, ou ajoutez une entité ci-dessus.<br />
            Ensuite : <b>clic droit</b> sur un nœud pour pivoter, <b>glisser</b> d'une poignée à l'autre pour relier,<br /><b>Sélection</b> pour en choisir plusieurs avec un cadre.
          </div>
        )}
        <ReactFlow
          nodes={view} edges={edges} nodeTypes={nodeTypes} fitView
          onNodesChange={onNodesChange} onEdgesChange={onEdgesChange} onConnect={onConnect}
          onNodeClick={(_, n) => { setSelNode(n.id); setSelEdge(null); setMenu(null); }}
          onEdgeClick={(_, e) => { setSelEdge(e.id); setSelNode(null); setMenu(null); }}
          onNodeContextMenu={openMenu}
          onPaneClick={() => { setMenu(null); setSelNode(null); setSelEdge(null); }}
          deleteKeyCode={["Delete", "Backspace"]} selectionOnDrag={boxing} panOnDrag={!boxing} selectionMode={SelectionMode.Partial}
        >
          <Background gap={20} />
          <Controls />
          <MiniMap pannable zoomable nodeColor={(n) => TYPE[(n.data as NData).type]?.color ?? "#888"} />
        </ReactFlow>

      {(node || edge) && (
        <aside className="inspector">
          {node && (
            <>
              <div className="gtype" style={{ color: TYPE[node.type]?.color }}><span className="code">{TYPE[node.type]?.icon}</span> {TYPE[node.type]?.label ?? node.type}</div>
              <input className="title" value={node.label} onChange={(e) => patchNode({ label: e.target.value })} />
              {node.snippet && <p className="muted">{node.snippet}</p>}
              <dl>
                {node.source !== "manual" && <><dt>Source</dt><dd>{node.source} ({REL[node.reliability] ?? node.reliability})</dd></>}
                {node.date && <><dt>Date</dt><dd>{node.date.slice(0, 10)}</dd></>}
                {node.country && <><dt>Pays</dt><dd>{node.country}</dd></>}
                <dt>Collecté</dt><dd>{node.collected_at.slice(0, 10)}</dd>
              </dl>
              {node.url && <a href={node.url} target="_blank" rel="noreferrer">Ouvrir la source</a>}
              <label>Note<textarea rows={5} value={node.note} onChange={(e) => patchNode({ note: e.target.value })} /></label>
              <button onClick={(e) => { const n = nodes.find((x) => x.id === selNode)!; openMenu(e, n); }}>Pivoter…</button>
              <button className="danger" onClick={() => dropNodes([selNode!])}>Retirer de la carte</button>
            </>
          )}
          {edge && (
            <>
              <div className="gtype">Lien</div>
              <label>Nature<input value={String(edge.label ?? "")} onChange={(e) => patchEdge({ label: e.target.value })} /></label>
              <p className="muted">{ORIGIN[(edge.data as unknown as GEdge).origin] ?? ""}</p>
              {(edge.data as unknown as GEdge).origin === "suggested" && (
                <button onClick={() => accept(edge.id)}>
                  Valider la correspondance
                </button>
              )}
              {(edge.data as unknown as GEdge).evidence_url && <a href={(edge.data as unknown as GEdge).evidence_url} target="_blank" rel="noreferrer">Preuve</a>}
              <label>Note<textarea rows={4} value={(edge.data as unknown as GEdge).note ?? ""} onChange={(e) => patchEdge({ note: e.target.value })} /></label>
              <button className="danger" onClick={() => { setEdges((es) => es.filter((e) => e.id !== selEdge)); setSelEdge(null); }}>Supprimer le lien</button>
            </>
          )}
        </aside>
      )}
        </div>

        {menu && (
          <div className="ctx" style={{ left: menu.x, top: menu.y }}>
            <div className="ctx-title">Pivoter depuis « {menu.node.label} »</div>
            {menu.pivots.length === 0 && <div className="muted">Aucun pivot pour ce type.</div>}
            {menu.pivots.map((p) => <button key={p.id} onClick={() => runPivot(menu.node, p.id, p.label)}>{p.label}</button>)}
            <button className="danger" onClick={() => dropNodes([menu.node.id])}>Retirer de la carte</button>
          </div>
        )}
      </div>

    </div>
  );
}
