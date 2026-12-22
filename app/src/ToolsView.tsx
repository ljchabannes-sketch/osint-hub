import { useEffect, useMemo, useState } from "react";
import { rpc } from "./api";
import { BuiltinTools } from "./BuiltinTools";

type Tool = { name: string; category: string; url: string; description: string };

export function ToolsView() {
  const [tools, setTools] = useState<Tool[]>([]);
  const [q, setQ] = useState("");
  useEffect(() => { rpc<Tool[]>("catalog").then(setTools).catch(() => {}); }, []);
  const groups = useMemo(() => {
    const f = tools.filter((t) => `${t.name} ${t.description} ${t.category}`.toLowerCase().includes(q.toLowerCase()));
    return Object.entries(f.reduce<Record<string, Tool[]>>((a, t) => ((a[t.category] ??= []).push(t), a), {}));
  }, [tools, q]);
  return (
    <div className="aiview">
      <h2>Outils</h2>
      <BuiltinTools />
      <h3>Outils externes</h3>
      <p className="muted">Outils OSINT reconnus, ouverts dans votre navigateur. Ils ne sont pas intégrés à l'application : vérifiez leurs conditions d'utilisation. Les outils de profilage de personnes (reconnaissance faciale, recherche de pseudos) sont volontairement exclus.</p>
      <input placeholder="Filtrer…" value={q} onChange={(e) => setQ(e.target.value)} />
      {groups.map(([cat, list]) => (
        <section key={cat} className="card">
          <h3>{cat}</h3>
          {list.map((t) => (
            <div key={t.name} className="row">
              <a className="donate" href={t.url} target="_blank" rel="noreferrer">{t.name}</a>
              <span className="muted">{t.description}</span>
            </div>
          ))}
        </section>
      ))}
    </div>
  );
}
