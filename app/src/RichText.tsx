import { Fragment, ReactNode } from "react";

export type Refs = Record<string, { node?: string; url?: string; title: string }>;

/** Markdown minimal (titres, listes, gras, code) et numéros de source cliquables. Construit des éléments React, jamais de HTML brut.
 *  Une adresse écrite par l'IA n'est cliquable que si c'est exactement celle d'une source vérifiée par le moteur : une page piégée
 *  pourrait sinon lui faire écrire un lien qui emporte des données de l'enquête. */
export function RichText({ text, refs = {}, onNode }: { text: string; refs?: Refs; onNode?: (id: string) => void }) {
  const known = new Set(Object.values(refs).map((r) => r.url).filter(Boolean));
  const cite = (key: string, k: number): ReactNode => {
    const r = refs[key];
    if (r?.node && onNode) return <button key={k} className="cite" title={r.title} onClick={() => onNode(r.node!)}>{key}</button>;
    if (r?.url && /^https?:\/\//i.test(r.url)) return <a key={k} className="cite" title={r.title} href={r.url} target="_blank" rel="noreferrer">{key}</a>;
    return key;
  };
  const inline = (s: string): ReactNode[] => s.split(/(\*\*[^*]+\*\*|`[^`]+`|\[[^[\]]*\]|https?:\/\/[^\s<>"')\]]+)/g).map((p, k) => {
    if (/^\*\*.+\*\*$/.test(p)) return <b key={k}>{inline(p.slice(2, -2))}</b>;
    if (/^`.+`$/.test(p)) return <code key={k}>{p.slice(1, -1)}</code>;
    if (known.has(p)) return <a key={k} href={p} target="_blank" rel="noreferrer">{p}</a>;
    if (p.startsWith("[")) return <Fragment key={k}>{p.split(/(\b[CRP]\d+\b)/g).map((x, j) => (/^[CRP]\d+$/.test(x) ? cite(x, j) : x))}</Fragment>;
    return p;
  });
  return (
    <div className="rich">
      {text.split("\n").map((l, k) => {
        const h = l.match(/^#{1,4}\s+(.*)/), li = l.match(/^(\s*)(?:[-*•]|(\d+)[.)])\s+(.*)/);
        if (h) return <h4 key={k}>{inline(h[1])}</h4>;
        if (li) return <div key={k} className="li" style={{ marginLeft: Math.min(li[1].length, 6) * 6 }}><span>{li[2] ? `${li[2]}.` : "•"}</span><div>{inline(li[3])}</div></div>;
        return l.trim() ? <p key={k}>{inline(l)}</p> : null;
      })}
    </div>
  );
}
