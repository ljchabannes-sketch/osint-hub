import { useEffect, useRef, useState } from "react";
import { listen } from "@tauri-apps/api/event";
import { activeCase, caseChanged, cancelJob, cases, chatApi, ChatMsg, ChatOut, ChatStep, ChatSuggestion, links, watch } from "./api";
import { ExploreRequest } from "./Board";
import { RichText } from "./RichText";

const TOOL: Record<string, string> = {
  search: "Recherche", expand: "Registres liés", read_page: "Lecture de page", domain: "Analyse de domaine",
  exploited: "Failles exploitées", links: "Indices communs", memory: "Mémoire",
};
function Step({ s }: { s: ChatStep }) {
  const end = s.refused ? "refusé" : s.error ? "indisponible" : `${s.count} résultat(s)`;
  return <div className="step" title={s.error ?? s.purpose}>{TOOL[s.tool] ?? s.tool}{s.query ? ` : ${s.query}` : ""} · {end}{s.purpose ? <div className="muted">{s.purpose}</div> : null}</div>;
}

type Turn = ChatMsg & { out?: ChatOut };

export function ChatPanel({ onExplore, onClose, onNode }: { onNode: (id: string) => void; onExplore: (r: ExploreRequest) => void; onClose: () => void }) {
  const [turns, setTurns] = useState<Turn[]>(() => JSON.parse(sessionStorage.getItem("chat") || "[]"));
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<Record<string, string>>({});
  const [live, setLive] = useState<ChatStep[]>([]);
  const job = useRef("");
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => { sessionStorage.setItem("chat", JSON.stringify(turns.slice(-40))); end.current?.scrollIntoView({ behavior: "smooth" }); }, [turns, busy]);

  useEffect(() => {
    let off: (() => void) | undefined, gone = false;
    listen<{ stream_id: string; steps: ChatStep[] }>("chat:progress", ({ payload }) => { if (payload.stream_id === job.current) setLive(payload.steps); }).then((f) => { if (gone) f(); else off = f; }).catch(() => {});
    return () => { gone = true; off?.(); };
  }, []);

  async function send(q = text) {
    if (!q.trim() || busy) return;
    const next: Turn[] = [...turns, { role: "user", content: q.trim() }];
    setTurns(next); setText(""); setLive([]); setBusy(true);
    job.current = crypto.randomUUID();
    try {
      const out = await chatApi.send(next.map(({ role, content }) => ({ role, content })), activeCase.get(), job.current);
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
    <aside className="chat">
      <div className="chat-head">
        <b>Assistant</b>
        <span className="muted small">voit la carte ouverte</span>
        <span className="spacer" />
        <button className="link" onClick={() => { setTurns([]); setDone({}); }}>Effacer</button>
        <button className="link" onClick={onClose}>×</button>
      </div>
      <div className="chat-body">
        {turns.length === 0 && (
          <div className="muted small">
            Posez une question sur votre enquête. L'assistant enquête seul : recherches, registres, pages publiques, recoupements. Il vous
            propose ensuite des actions (ajouter à la carte, explorer, surveiller) que vous validez d'un clic.
            <div className="chips" style={{ marginTop: 8 }}>
              {["Enquête à fond sur la carte ouverte", "Trouve les liens les plus discrets", "Quels liens restent à vérifier ?", "Que manque-t-il pour conclure ?"].map((e) =>
                <button key={e} className="chip" onClick={() => send(e)}>{e}</button>)}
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
            {t.out?.provider && <div className="muted small">{t.out.provider} · <button className="link" onClick={() => navigator.clipboard.writeText(t.content)}>Copier</button></div>}
          </div>
        ))}
        {busy && <div className="msg assistant">{live.map((s, j) => <Step key={j} s={s} />)}<div className="muted">L'assistant enquête, cela peut prendre quelques minutes…</div></div>}
        <div ref={end} />
      </div>
      <form className="chat-input" onSubmit={(e) => { e.preventDefault(); send(); }}>
        <textarea rows={2} value={text} placeholder="Votre question…" onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } }} />
        {busy ? <button type="button" onClick={() => cancelJob(job.current)}>Arrêter</button> : <button disabled={!text.trim()}>Envoyer</button>}
      </form>
    </aside>
  );
}
