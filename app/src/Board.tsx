import {
  addEdge, Background, Controls, Edge, Handle, MarkerType, MiniMap, Node, NodeProps, Position, ReactFlow,
  ReactFlowProvider, useEdgesState, useNodesState, Connection,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { useCallback, useEffect, useRef, useState } from "react";
import { listen } from "@tauri-apps/api/event";
import { activeCase, links, CaseDiff, CaseSummary, cases, explore, ExploreProgress, GEdge, GNode } from "./api";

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

export function BoardView(props: { request: ExploreRequest | null; onConsumed: () => void }) {
  return <ReactFlowProvider><Board {...props} /></ReactFlowProvider>;
}

function Board({ request, onConsumed }: { request: ExploreRequest | null; onConsumed: () => void }) {
  const [summary, setSummary] = useState<string | null>(null);
  const [diff, setDiff] = useState<CaseDiff | null>(null);
  const [showSummary, setShowSummary] = useState(true);
  const [log, setLog] = useState<string[]>([]);
  const [exploring, setExploring] = useState(false);
  const [aiName, setAiName] = useState<string | null>(null);
  const [list, setList] = useState<CaseSummary[]>([]);
  const [caseId, setCaseId] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [nodes, setNodes, onNodesChange] = useNodesState<Node<NData>>([]);
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>([]);
  const [selNode, setSelNode] = useState<string | null>(null);
  const [selEdge, setSelEdge] = useState<string | null>(null);
  const [menu, setMenu] = useState<{ x: number; y: number; node: GNode; pivots: { id: string; label: string }[] } | null>(null);
  const [msg, setMsg] = useState("");
  const loaded = useRef(false);

  const refreshList = () => cases.list().then(setList);

  async function open(id: string) {
    loaded.current = false;
    const c = await cases.get(id);
    activeCase.set(id);
    setCaseId(id); setName(c.name);
    setNodes(c.nodes.map(toFlowNode)); setEdges(c.edges.map(toFlowEdge)); setSummary(c.summary ?? null); setDiff(c.diff ?? null);
    setSelNode(null); setSelEdge(null);
    setTimeout(() => (loaded.current = true), 0);
  }

  useEffect(() => {
    explore.aiStatus().then((s) => setAiName(s.provider)).catch(() => {});
    if (request) { onConsumed(); runExplore(request); return; }
    activeCase.ensure().then(open).then(refreshList);
  }, []);

  /** Exploration automatique : la carte se remplit au fil des événements du moteur. */
  async function runExplore(r: ExploreRequest) {
    loaded.current = false; // pas de sauvegarde côté interface pendant que le moteur écrit le dossier
    setExploring(true); setLog([`Exploration de « ${r.question} »…`]); setSummary(null);
    setNodes([]); setEdges([]); setSelNode(null); setSelEdge(null); setName(`Exploration : ${r.question}`);
    const stream_id = crypto.randomUUID();
    let unlisten = () => {};
    try {
      unlisten = await listen<ExploreProgress>("explore:progress", ({ payload: p }) => {
        if (p.stream_id !== stream_id) return;
        setCaseId(p.case_id);
        setLog((l) => [...l, p.message]);
        if (p.nodes.length) setNodes((ns) => { const have = new Set(ns.map((n) => n.id)); return [...ns, ...p.nodes.filter((n) => !have.has(n.id)).map(toFlowNode)]; });
        if (p.edges.length) setEdges((es) => { const have = new Set(es.map((e) => e.id)); return [...es, ...p.edges.filter((e) => !have.has(e.id)).map(toFlowEdge)]; });
      });
    } catch { /* sans événements : on aura le résultat final */ }
    try {
      const out = await explore.run(r.question, stream_id, r.depth, r.maxNodes);
      if (out.refused) { setLog((l) => [...l, `Hors périmètre : ${out.refused!.reason} Alternative : ${out.refused!.alternative}`]); return; }
      if (out.case) { await open(out.case.id); setShowSummary(true); }
    } catch (e) {
      setLog((l) => [...l, `Erreur : ${e}`]);
    } finally {
      unlisten(); setExploring(false); refreshList();
    }
  }

  // sauvegarde automatique, différée
  useEffect(() => {
    if (!caseId || !loaded.current) return;
    const t = setTimeout(() => {
      const g = fromFlow(nodes, edges);
      cases.save(caseId, g.nodes, g.edges, name).then(refreshList);
    }, 600);
    return () => clearTimeout(t);
  }, [nodes, edges, name, caseId]);

  const flash = (m: string) => { setMsg(m); setTimeout(() => setMsg(""), 5000); };
  const [linking, setLinking] = useState(false);
  async function findLinks() {
    if (!caseId) return;
    setLinking(true); flash("Recherche de liens : lecture des pages publiques des entités (robots.txt respecté)…");
    try {
      const r = await links.find(caseId);
      await open(caseId);
      flash(`${r.edges.length} lien(s) trouvé(s) entre sources, en pointillés : à vérifier dans l'inspecteur.${r.ai ? "" : " (sans IA : indices bruts)"}`);
    } catch (x) { flash(String(x)); } finally { setLinking(false); }
  }
  useEffect(() => {
    const h = (e: Event) => { const id = (e as CustomEvent).detail; if (id === caseId) open(id); };
    window.addEventListener("case-changed", h);
    return () => window.removeEventListener("case-changed", h);
  }, [caseId]);

  const onConnect = useCallback((c: Connection) => {
    const label = prompt("Nature du lien (ex. filiale de, attributaire de, héberge)", "lié à");
    if (label === null) return;
    const e: GEdge = { id: `m-${crypto.randomUUID().slice(0, 8)}`, source: c.source!, target: c.target!, label, origin: "manual", note: "" };
    setEdges((es) => addEdge(toFlowEdge(e), es));
  }, [setEdges]);

  async function openMenu(ev: React.MouseEvent, n: Node<NData>) {
    ev.preventDefault();
    const node = { ...n.data, x: n.position.x, y: n.position.y };
    setMenu({ x: ev.clientX, y: ev.clientY, node, pivots: await cases.pivots(node) });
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

  function addManual(type: string) {
    const label = prompt(type === "note" ? "Texte de la note" : `Nom (${TYPE[type].label})`);
    if (!label) return;
    const n: GNode = {
      id: `manual:${crypto.randomUUID().slice(0, 8)}`, type, label, source: "manual", source_id: "", url: "",
      snippet: "", date: null, country: null, reliability: "unverified", collected_at: new Date().toISOString(),
      note: "", x: 40 + Math.random() * 200, y: 40 + Math.random() * 200,
    };
    setNodes((ns) => [...ns, toFlowNode(n)]);
  }

  async function newCase() {
    const n = prompt("Nom du dossier", "Nouvelle enquête");
    if (!n) return;
    const c = await cases.create(n);
    await refreshList();
    open(c.id);
  }

  async function removeCase() {
    if (!caseId || !confirm(`Supprimer définitivement le dossier « ${name} » ?`)) return;
    await cases.remove(caseId);
    localStorage.removeItem("activeCase");
    activeCase.ensure().then(open).then(refreshList);
  }

  async function exportMd() {
    if (!caseId) return;
    const md = await cases.markdown(caseId);
    await navigator.clipboard.writeText(md);
    const url = URL.createObjectURL(new Blob([md], { type: "text/markdown" }));
    Object.assign(document.createElement("a"), { href: url, download: `${name || "dossier"}.md` }).click();
    flash("Rapport Markdown copié dans le presse-papiers.");
  }

  const node = nodes.find((n) => n.id === selNode)?.data;
  const edge = edges.find((e) => e.id === selEdge);
  const patchNode = (p: Partial<GNode>) => setNodes((ns) => ns.map((n) => (n.id === selNode ? { ...n, data: { ...n.data, ...p } } : n)));
  const patchEdge = (p: Partial<GEdge>) => setEdges((es) => es.map((e) => (e.id === selEdge
    ? { ...e, label: p.label ?? e.label, data: { ...e.data, ...p } } : e)));

  return (
    <div className="board">
      <aside className="cases">
        <button className="primary" onClick={newCase}>+ Dossier</button>
        {list.map((c) => (
          <button key={c.id} className={`case ${c.id === caseId ? "on" : ""}`} onClick={() => open(c.id)}>
            <span>{c.name}</span><small>{c.nodes} entités · {c.edges} liens</small>
          </button>
        ))}
      </aside>

      <div className="canvas">
        <div className="btoolbar">
          <input className="title" value={name} onChange={(e) => setName(e.target.value)} />
          <span className="muted">Ajouter :</span>
          {["organization", "domain", "topic", "note"].map((t) => (
            <button key={t} onClick={() => addManual(t)}>+ {TYPE[t].label}</button>
          ))}
          <span className="spacer" />
          <span className="muted" title="Fournisseur utilisé pour le tri des pistes et la synthèse">IA : {aiName ?? "aucune"}</span>
          {summary && <button onClick={() => setShowSummary(!showSummary)}>Synthèse</button>}
          <button disabled={linking || !caseId} onClick={findLinks} title="Compare les entités entre sources et lit leurs pages web publiques">{linking ? "Liens…" : "Trouver des liens"}</button>
          <button onClick={exportMd}>Exporter (Markdown)</button>
          <button onClick={removeCase}>Supprimer</button>
        </div>
        {msg && <div className="toast">{msg}</div>}
        {(exploring || (log.length > 0 && !summary)) && (
          <div className="explog">
            <b>{exploring ? "Exploration en cours…" : "Exploration"}</b> <span className="muted">{nodes.length} entités · {edges.length} liens</span>
            {log.slice(-6).map((l, k) => <div key={k}>{l}</div>)}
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
                <button className="link" onClick={() => open(diff.previous_case_id)}>Ouvrir la carte du {diff.previous_date}</button>
              </div>
            )}
            <div className="md">{summary}</div>
          </div>
        )}
        {nodes.length === 0 && !exploring && (
          <div className="hint">
            Carte vide. Depuis <b>Recherche</b>, cliquez « Ajouter à la carte » sur un résultat, ou ajoutez une entité ci-dessus.<br />
            Ensuite : <b>clic droit</b> sur un nœud pour pivoter, <b>glisser</b> d'une poignée à l'autre pour relier.
          </div>
        )}
        <ReactFlow
          nodes={nodes} edges={edges} nodeTypes={nodeTypes} fitView
          onNodesChange={onNodesChange} onEdgesChange={onEdgesChange} onConnect={onConnect}
          onNodeClick={(_, n) => { setSelNode(n.id); setSelEdge(null); setMenu(null); }}
          onEdgeClick={(_, e) => { setSelEdge(e.id); setSelNode(null); setMenu(null); }}
          onNodeContextMenu={openMenu}
          onPaneClick={() => { setMenu(null); setSelNode(null); setSelEdge(null); }}
          deleteKeyCode={["Delete"]}
        >
          <Background gap={20} />
          <Controls />
          <MiniMap pannable zoomable nodeColor={(n) => TYPE[(n.data as NData).type]?.color ?? "#888"} />
        </ReactFlow>

        {menu && (
          <div className="ctx" style={{ left: menu.x, top: menu.y }}>
            <div className="ctx-title">Pivoter depuis « {menu.node.label} »</div>
            {menu.pivots.length === 0 && <div className="muted">Aucun pivot pour ce type.</div>}
            {menu.pivots.map((p) => <button key={p.id} onClick={() => runPivot(menu.node, p.id, p.label)}>{p.label}</button>)}
          </div>
        )}
      </div>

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
              <button className="danger" onClick={() => { setNodes((ns) => ns.filter((n) => n.id !== selNode)); setEdges((es) => es.filter((e) => e.source !== selNode && e.target !== selNode)); setSelNode(null); }}>Retirer de la carte</button>
            </>
          )}
          {edge && (
            <>
              <div className="gtype">Lien</div>
              <label>Nature<input value={String(edge.label ?? "")} onChange={(e) => patchEdge({ label: e.target.value })} /></label>
              <p className="muted">{ORIGIN[(edge.data as unknown as GEdge).origin] ?? ""}</p>
              {(edge.data as unknown as GEdge).origin === "suggested" && (
                <button onClick={() => { patchEdge({ origin: "manual" }); setEdges((es) => es.map((e) => (e.id === selEdge ? { ...e, style: { stroke: "#b7a76a" } } : e))); }}>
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
  );
}
