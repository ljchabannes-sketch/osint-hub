import { useEffect, useRef, useState } from "react";
import { activeCase, caseChanged, cases, chatApi, ChatMsg, ChatOut, ChatSuggestion, links, watch } from "./api";
import { ExploreRequest } from "./Board";

type Turn = ChatMsg & { out?: ChatOut };

export function ChatPanel({ onExplore, onClose }: { onExplore: (r: ExploreRequest) => void; onClose: () => void }) {
  const [turns, setTurns] = useState<Turn[]>(() => JSON.parse(sessionStorage.getItem("chat") || "[]"));
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<Record<string, string>>({});
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => { sessionStorage.setItem("chat", JSON.stringify(turns.slice(-40))); end.current?.scrollIntoView({ behavior: "smooth" }); }, [turns, busy]);

  async function send(q = text) {
    if (!q.trim() || busy) return;
    const next: Turn[] = [...turns, { role: "user", content: q.trim() }];
    setTurns(next); setText(""); setBusy(true);
    try {
      const out = await chatApi.send(next.map(({ role, content }) => ({ role, content })), activeCase.get());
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
            Posez une question sur votre enquête. L'assistant peut chercher seul dans les sources ouvertes ; il vous
            propose ensuite des actions (ajouter à la carte, explorer, surveiller) que vous validez d'un clic.
            <div className="chips" style={{ marginTop: 8 }}>
              {["Résume la carte ouverte", "Quels liens restent à vérifier ?", "Que manque-t-il pour conclure ?"].map((e) =>
                <button key={e} className="chip" onClick={() => send(e)}>{e}</button>)}
            </div>
          </div>
        )}
        {turns.map((t, k) => (
          <div key={k} className={`msg ${t.role}`}>
            {t.out?.steps.map((s, j) => <div key={j} className="step">{s.tool === "search" ? "Recherche" : "Mémoire"} : {s.query} · {s.refused ? "refusé" : `${s.count} résultat(s)`}</div>)}
            <div className="md">{t.content}</div>
            {t.out?.suggestions.map((s, j) => {
              const key = `${k}-${j}`;
              return <button key={key} className="sugg" disabled={!!done[key]} onClick={() => apply(s, key)}>{s.label}{done[key] ? ` — ${done[key]}` : ""}</button>;
            })}
            {t.out?.provider && <div className="muted small">{t.out.provider}</div>}
          </div>
        ))}
        {busy && <div className="msg assistant muted">Réflexion et recherche…</div>}
        <div ref={end} />
      </div>
      <form className="chat-input" onSubmit={(e) => { e.preventDefault(); send(); }}>
        <textarea rows={2} value={text} placeholder="Votre question…" onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } }} />
        <button disabled={busy || !text.trim()}>Envoyer</button>
      </form>
    </aside>
  );
}
