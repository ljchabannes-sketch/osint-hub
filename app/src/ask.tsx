import { useEffect, useRef, useState } from "react";

/** Fenêtres de question de l'application : celles du navigateur (prompt, confirm) manquent dans certaines versions du système. */
type Req = {
  title: string; text?: string; value?: string; ok?: string; danger?: boolean; only?: boolean; secret?: boolean;
  choices?: [string, string][]; done: (v: string | null) => void;
};
let show: (r: Req) => void = (r) => r.done(null);
const ask = (r: Omit<Req, "done">) => new Promise<string | null>((done) => show({ ...r, done }));

/** Texte saisi, ou null si l'on annule. */
export const askText = (title: string, value = "", o: { text?: string; ok?: string; secret?: boolean } = {}) => ask({ title, value, ...o });
export const askOk = async (title: string, text?: string, ok = "Supprimer") => (await ask({ title, text, ok, danger: true })) !== null;
/** Information à lire, avec un seul bouton. */
export const tell = (title: string, text: string, ok = "J'ai compris") => ask({ title, text, ok, only: true });
export const askPick = (title: string, choices: [string, string][]) => ask({ title, choices });

export function Asker() {
  const [req, setReq] = useState<Req | null>(null);
  const [value, setValue] = useState("");
  const box = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    show = (r) => { setReq((old) => { old?.done(null); return r; }); setValue(r.value ?? ""); };
    return () => { show = (r) => r.done(null); };
  }, []);
  useEffect(() => {
    if (!req || !box.current) return;
    if (!box.current.open) box.current.showModal();
    box.current.querySelector("input")?.select();
  }, [req]);
  if (!req) return null;
  const end = (v: string | null) => { box.current?.close(); setReq(null); req.done(v); };
  return (
    <dialog ref={box} className="ask" aria-labelledby="ask-title" onCancel={(e) => { e.preventDefault(); end(null); }}
      onMouseDown={(e) => { if (e.target === box.current) end(null); }}>
      <form onSubmit={(e) => { e.preventDefault(); if (req.value === undefined || value.trim()) end(value); }}>
        <b id="ask-title">{req.title}</b>
        {req.text && <p className="muted">{req.text}</p>}
        {req.value !== undefined && <input aria-labelledby="ask-title" type={req.secret ? "password" : "text"} autoComplete="off" value={value} onChange={(e) => setValue(e.target.value)} />}
        {req.choices && <div className="ask-list">{req.choices.map(([id, label]) => <button type="button" key={id} onClick={() => end(id)}>{label}</button>)}</div>}
        <div className="ask-row">
          {!req.only && <button type="button" onClick={() => end(null)}>Annuler</button>}
          {!req.choices && <button className={req.danger ? "danger" : "primary"} disabled={req.value !== undefined && !value.trim()}>{req.ok ?? "Valider"}</button>}
        </div>
      </form>
    </dialog>
  );
}
