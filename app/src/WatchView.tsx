import { useEffect, useState } from "react";
import { askOk } from "./ask";
import { activeCase, Alert, watch, Watch } from "./api";

const INTERVALS: [string, number][] = [["toutes les 6 h", 6], ["chaque jour", 24], ["chaque semaine", 168], ["chaque mois", 720]];

export function WatchView({ onOpenCase }: { onOpenCase: (id: string) => void }) {
  const [list, setList] = useState<Watch[]>([]);
  const [alerts, setAlerts] = useState<Alert[]>([]);
  const [q, setQ] = useState("");
  const [every, setEvery] = useState(168);
  const [err, setErr] = useState("");
  const reload = async () => {
    setList(await watch.list());
    setAlerts((await watch.alerts()).alerts);
  };
  useEffect(() => { reload(); const t = setInterval(reload, 15000); return () => clearInterval(t); }, []);

  async function add() {
    setErr("");
    try { await watch.add(q, every, activeCase.get()); setQ(""); reload(); } catch (x) { setErr(String(x)); }
  }

  return (
    <div className="aiview">
      <h2>Veille</h2>
      <p className="muted">
        Une question surveillée est ré-explorée automatiquement ; chaque passage produit une nouvelle carte comparée à
        la précédente, et une alerte signale les entités apparues ou disparues. La veille tourne tant que l'application
        est ouverte ; un passage manqué est rattrapé à la réouverture.
      </p>
      <section className="card">
        <h3>Nouvelle surveillance</h3>
        <div className="row">
          <input value={q} placeholder="ex. Airbus Defence and Space" style={{ minWidth: 320 }} onChange={(e) => setQ(e.target.value)} />
          <select value={every} onChange={(e) => setEvery(Number(e.target.value))}>
            {INTERVALS.map(([l, h]) => <option key={h} value={h}>{l}</option>)}
          </select>
          <button disabled={!q.trim()} onClick={add}>Surveiller</button>
        </div>
        {err && <p className="error">{err}</p>}
      </section>

      <section className="card">
        <h3>Alertes</h3>
        {alerts.length === 0 && <p className="muted">Aucune alerte pour l'instant.</p>}
        {alerts.map((a) => (
          <div key={a.id} className={`alert ${a.read ? "" : "unread"}`}>
            <div><b>{a.question}</b> <span className="muted">· {a.ts.slice(0, 16).replace("T", " ")}</span></div>
            <div>+ {a.n_new} nouvelle(s) · − {a.n_gone} absente(s)</div>
            {a.new_labels.length > 0 && <div className="muted small">Nouvelles : {a.new_labels.slice(0, 10).join(", ")}</div>}
            <button className="link" onClick={() => { watch.read(a.id); onOpenCase(a.case_id); }}>Ouvrir la carte</button>
            <button className="link muted" onClick={() => watch.removeAlerts(a.id).then(reload)}>Supprimer</button>
          </div>
        ))}
        {alerts.some((a) => !a.read) && <button className="link" onClick={() => watch.read().then(reload)}>Tout marquer comme lu</button>}
        {alerts.length > 1 && <button className="link danger" onClick={async () => { if (await askOk("Supprimer toutes les alertes ?", "Les surveillances et les cartes sont conservées.")) watch.removeAlerts().then(reload); }}>Tout supprimer</button>}
      </section>

      <section className="card">
        <h3>Surveillances</h3>
        {list.length === 0 && <p className="muted">Aucune question surveillée.</p>}
        {list.map((w) => (
          <div key={w.id} className="row watch-row">
            <b>{w.question}</b>
            <select value={w.interval_hours} onChange={(e) => watch.update(w.id, { interval_hours: Number(e.target.value) }).then(reload)}>
              {INTERVALS.map(([l, h]) => <option key={h} value={h}>{l}</option>)}
            </select>
            <span className="muted small">
              {w.running ? "en cours…" : `dernier : ${w.last_run?.slice(0, 16).replace("T", " ") ?? "jamais"} · prochain : ${w.next_run.slice(0, 16).replace("T", " ")}`}
            </span>
            {w.last_error && <span className="error small" title={w.last_error}>erreur</span>}
            <label className="small"><input type="checkbox" checked={w.enabled} onChange={(e) => watch.update(w.id, { enabled: e.target.checked }).then(reload)} /> active</label>
            <button disabled={w.running} onClick={() => { watch.runNow(w.id).then(reload); setTimeout(reload, 500); }}>Lancer maintenant</button>
            {w.case_id && <button className="link" onClick={() => onOpenCase(w.case_id!)}>carte</button>}
            <button className="link danger" onClick={async () => { if (await askOk("Arrêter cette surveillance ?", `« ${w.question} » ne sera plus suivie. Ses cartes restent dans vos dossiers.`, "Arrêter")) watch.remove(w.id).then(reload); }}>Supprimer</button>
          </div>
        ))}
      </section>
    </div>
  );
}
