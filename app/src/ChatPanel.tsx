import { useEffect, useRef, useState } from "react";
import { listen } from "@tauri-apps/api/event";
import { activeCase, caseChanged, cancelJob, cases, chatApi, ChatLive, ChatMsg, ChatOut, ChatStep, ChatSuggestion, links, watch } from "./api";
import { ExploreRequest } from "./Board";
import { RichText } from "./RichText";

const TOOL: Record<string, string> = {
  search: "Recherche", expand: "Registres liés", read_page: "Lecture de page", domain: "Analyse de domaine",
  exploited: "Failles exploitées", links: "Indices communs", memory: "Mémoire",
};
function Step({ s }: { s: ChatStep }) {
  const end = s.running ? s.detail ?? "en cours…" : s.refused ? "refusé" : s.error ? "indisponible" : `${s.count} résultat(s)`;
  const mark = s.running ? "◌" : s.refused || s.error ? "✕" : "✓";
  return <div className={`step ${s.running ? "running" : ""}`} title={s.error ?? s.purpose}><span className="state" aria-hidden="true">{mark}</span> {TOOL[s.tool] ?? s.tool}{s.query ? ` : ${s.query}` : ""} · {end}{s.seconds != null ? ` · ${s.seconds.toFixed(1).replace(".", ",")} s` : ""}{s.purpose ? <div className="muted">{s.purpose}</div> : null}</div>;
}

/** Ce que l'assistant fait en ce moment : étapes, phase, raisonnement résumé, réponse qui s'écrit. */
function Progress({ live, since }: { live: ChatLive | null; since: number }) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => { const t = setInterval(() => setNow(Date.now()), 1000); return () => clearInterval(t); }, []);
  return (
    <div className="msg assistant">
      {live?.steps.map((s, j) => <Step key={j} s={s} />)}
      <div className="phase" role="status">{live?.phase || "Démarre"}<span className="muted" aria-hidden="true"> · {Math.max(0, Math.round((now - since) / 1000))} s</span></div>
      {live?.thought && !live.draft && !live.steps.some((s) => s.purpose === live.thought) && <div className="thought">{live.thought}</div>}
      {live?.draft && <RichText text={live.draft} />}
    </div>
  );
}

type Turn = ChatMsg & { out?: ChatOut };

/** Reste monté même fermé : la réponse en cours continue et s'affiche au retour. */
export function ChatPanel({ open, onBusy, onExplore, onClose, onNode }: { open: boolean; onBusy: (b: boolean) => void; onNode: (id: string) => void; onExplore: (r: ExploreRequest) => void; onClose: () => void }) {
  const [turns, setTurns] = useState<Turn[]>(() => JSON.parse(sessionStorage.getItem("chat") || "[]"));
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<Record<string, string>>({});
  const [live, setLive] = useState<ChatLive | null>(null);
  const [since, setSince] = useState(0);
  const [deep, setDeep] = useState(() => localStorage.getItem("chat-deep") === "1");
  const pace = (d: boolean) => { setDeep(d); localStorage.setItem("chat-deep", d ? "1" : "0"); };
  useEffect(() => { onBusy(busy); }, [busy]);
  useEffect(() => { if (open) end.current?.scrollIntoView(); }, [open]);
  // dossier transmis avec la question ; l'utilisateur peut choisir de l'ignorer
  const [mapName, setMapName] = useState<string | null>(null);
  const [useMap, setUseMap] = useState(true);
  useEffect(() => {
    let last = activeCase.get();
    const read = () => {
      const id = activeCase.get();
      if (id !== last) { last = id; setUseMap(true); }
      if (id) cases.get(id).then((c) => setMapName(c.name)).catch(() => setMapName(null)); else setMapName(null);
    };
    read();
    window.addEventListener("active-case", read); window.addEventListener("case-changed", read);
    return () => { window.removeEventListener("active-case", read); window.removeEventListener("case-changed", read); };
  }, [open]);
  const job = useRef(""), warmed = useRef(false);
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => { sessionStorage.setItem("chat", JSON.stringify(turns.slice(-40))); end.current?.scrollIntoView({ behavior: "smooth" }); }, [turns, busy]);

  useEffect(() => {
    let off: (() => void) | undefined, gone = false;
    listen<ChatLive>("chat:progress", ({ payload }) => { if (payload.stream_id === job.current) setLive(payload); }).then((f) => { if (gone) f(); else off = f; }).catch(() => {});
    return () => { gone = true; off?.(); };
  }, []);

  // suit le texte qui s'écrit, sauf si l'utilisateur est remonté lire plus haut
  const body = useRef<HTMLDivElement>(null);
  useEffect(() => { const b = body.current; if (b && b.scrollHeight - b.scrollTop - b.clientHeight < 160) b.scrollTop = b.scrollHeight; }, [live]);

  async function send(q = text, thorough = deep) {
    if (!q.trim() || busy) return;
    const next: Turn[] = [...turns, { role: "user", content: q.trim() }];
    setTurns(next); setText(""); setLive(null); setSince(Date.now()); setBusy(true);
    job.current = crypto.randomUUID();
    try {
      const out = await chatApi.send(next.map(({ role, content }) => ({ role, content })), useMap ? activeCase.get() : null, job.current, thorough);
      if (out.cancelled) { setTurns([...next, { role: "assistant", content: "Réponse arrêtée à votre demande." }]); return; }
      setTurns([...next, { role: "assistant", content: out.reply, out }]);
    } catch (x) {
      setTurns([...next, { role: "assistant", content: `Erreur : ${x}` }]);
    } finally { setBusy(false); }
  }

  async function apply(s: ChatSuggestion, key: string) {
    try {
      if (s.type === "explore") { onExplore({ question: s.query, depth: 2, maxNodes: 60 }); setDone({ ...done, [key]: "lancée" }); return; }
      const cid = await activeCase.ensure();
      if (s.type === "add_to_map" && s.item) { await cases.addItem(cid, s.item); caseChanged(cid); setDone({ ...done, [key]: "ajouté" }); }
      if (s.type === "find_links") { setDone({ ...done, [key]: "en cours…" }); const r = await links.find(cid); caseChanged(cid); setDone({ ...done, [key]: `${r.edges.length} lien(s)` }); }
      if (s.type === "watch") { await watch.add(s.query, 168, cid); setDone({ ...done, [key]: "surveillé" }); }
    } catch (x) { setDone({ ...done, [key]: `erreur : ${x}` }); }
  }

  return (
    <aside className="chat" style={open ? undefined : { display: "none" }}>
      <div className="chat-head">
        <b>Assistant</b>
        <span className="spacer" />
        <button className="link" onClick={() => { setTurns([]); setDone({}); }}>Effacer</button>
        <button className="link" onClick={onClose}>×</button>
      </div>
      <div className="chat-body" ref={body}>
        {turns.length === 0 && (
          <div className="muted small">
            Posez une question sur votre enquête. L'assistant enquête seul : recherches, registres, pages publiques, recoupements. Il vous
            propose ensuite des actions (ajouter à la carte, explorer, surveiller) que vous validez d'un clic.
            <div className="chips" style={{ marginTop: 8 }}>
              {([["Enquête à fond sur la carte ouverte", true], ["Trouve les liens les plus discrets", true], ["Quels liens restent à vérifier ?", deep], ["Que manque-t-il pour conclure ?", deep]] as [string, boolean][]).map(([e, d]) =>
                <button key={e} className="chip" onClick={() => send(e, d)}>{e}</button>)}
            </div>
          </div>
        )}
        {turns.map((t, k) => (
          <div key={k} className={`msg ${t.role}`}>
            {t.out?.steps.map((s, j) => <Step key={j} s={s} />)}
            {t.role === "assistant" ? <RichText text={t.content} refs={t.out?.refs} onNode={onNode} /> : <div className="md">{t.content}</div>}
            {t.out?.suggestions.map((s, j) => {
              const key = `${k}-${j}`;
              return <button key={key} className="sugg" disabled={!!done[key]} onClick={() => apply(s, key)}>{s.label}{done[key] ? ` — ${done[key]}` : ""}</button>;
            })}
            {t.out?.map_ignored && <div className="muted small">Dossier « {t.out.map_ignored} » non utilisé : la question porte sur un autre sujet.</div>}
            {t.out?.provider && <div className="muted small">{t.out.provider} · <button className="link" onClick={() => navigator.clipboard.writeText(t.content)}>Copier</button></div>}
          </div>
        ))}
        {busy && <Progress live={live} since={since} />}
        <div ref={end} />
      </div>
      <div className="pace" role="group" aria-label="Rythme de l'assistant">
        <button aria-pressed={!deep} title="Quelques recherches, réponse courte" onClick={() => pace(false)}>Rapide</button>
        <button aria-pressed={deep} title="Enquête complète et recoupée, plusieurs minutes possibles" onClick={() => pace(true)}>Approfondi</button>
      </div>
      {mapName && (
        <div className="usemap">
          <span className={useMap ? "" : "off"} title={useMap ? "Pris en compte si votre question le concerne" : "Ignoré par l'assistant"}>Dossier : {mapName}</span>
          <button className="link" aria-pressed={!useMap} onClick={() => setUseMap(!useMap)}>{useMap ? "Ignorer" : "Utiliser"}</button>
        </div>
      )}
      <form className="chat-input" onSubmit={(e) => { e.preventDefault(); send(); }}>
        <textarea rows={2} value={text} onFocus={() => { if (!warmed.current && !busy) { warmed.current = true; chatApi.warm().catch(() => {}); } }} placeholder="Votre question…" onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } }} />
        {busy ? <button type="button" onClick={() => cancelJob(job.current)}>Arrêter</button> : <button disabled={!text.trim()}>Envoyer</button>}
      </form>
    </aside>
  );
}
