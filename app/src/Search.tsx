import { useEffect, useMemo, useRef, useState } from "react";
import { listen } from "@tauri-apps/api/event";
import { askOk, askText } from "./ask";
import { CaseSummary, activeCase, api, caseChanged, cases, Item, memory, saveCsv, SearchResult, Source, subjects, SubjectTrack } from "./api";
import type { ExploreRequest } from "./Board";

type Partial = { stream_id: string; source: string; items: Item[]; error: string | null };

const TYPES: Record<string, string> = {
  organization: "Organisations", domain: "Domaines", contract: "Marchés publics", event: "Actualités", sanction: "Sanctions", archive: "Archives web",
  document: "Documents", vulnerability: "Vulnérabilités", topic: "Sujets", person: "Responsables publics", account: "Réseaux sociaux",
};
const REL: Record<string, string> = { official: "Officiel", community: "Communautaire", unverified: "Non vérifié" };
const PERIODS: Record<string, number | null> = { "Toutes dates": null, "7 jours": 7, "30 jours": 30, "1 an": 365, "5 ans": 1825 };
const COUNTRIES = ["", "FR", "DE", "BE", "ES", "IT", "NL", "GB", "US", "CH", "LU", "PL", "PT", "IE"];
const EXAMPLES = ["Airbus", "data.gouv.fr", "maintenance aéronefs", "cybersécurité hôpital"];

type Sort = "relevance" | "date";

export function SearchView({ visible, onExplore, onOpenCase }: { visible: boolean; onExplore: (r: ExploreRequest) => void; onOpenCase: (id: string) => void }) {
  const [recent, setRecent] = useState<{ id: number; ts: string; kind: string; question: string; case_id: string | null; n_results: number }[]>([]);
  const reloadRecent = () => memory.recent(12).then(setRecent).catch(() => {});
  const [note, setNote] = useState("");
  useEffect(() => { if (visible) { reloadRecent(); setTimeout(() => input.current?.focus(), 0); } }, [visible]);
  const [depth, setDepth] = useState(2);
  const [maxNodes, setMaxNodes] = useState(60);
  const input = useRef<HTMLInputElement>(null);
  const [sources, setSources] = useState<Source[]>([]);
  const [q, setQ] = useState("");
  const [selSources, setSelSources] = useState<string[]>([]);
  const [types, setTypes] = useState<string[]>([]);
  const [country, setCountry] = useState("");
  const [period, setPeriod] = useState("Toutes dates");
  const [live, setLive] = useState(true);
  const [showFilters, setShowFilters] = useState(true);
  // filtres appliqués après coup, sans relancer la recherche
  const [relFilter, setRelFilter] = useState<string[]>([]);
  const [typeTab, setTypeTab] = useState<string>("all");
  const [sort, setSort] = useState<Sort>("relevance");

  const [res, setRes] = useState<SearchResult | null>(null);
  const [context, setContext] = useState(() => localStorage.getItem("osint-context") ?? "");
  const [subject, setSubject] = useState<SubjectTrack | null>(null);
  const [subjectBusy, setSubjectBusy] = useState(false);
  useEffect(() => { localStorage.setItem("osint-context", context); }, [context]);
  const [busy, setBusy] = useState(false);
  const [elapsed, setElapsed] = useState(0);
  const [err, setErr] = useState("");

  useEffect(() => { api.sources().then((s) => { setSources(s); setSelSources(s.map((x) => x.name)); }).catch(() => {}); }, []);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") { e.preventDefault(); setTimeout(() => { input.current?.focus(); input.current?.select(); }, 30); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  useEffect(() => {
    if (!busy) return;
    const t0 = Date.now();
    const id = setInterval(() => setElapsed(Math.round((Date.now() - t0) / 1000)), 250);
    return () => clearInterval(id);
  }, [busy]);

  async function run(query = q) {
    if (!query.trim() || busy) return;
    setQ(query); setBusy(true); setErr(""); setElapsed(0); setTypeTab("all"); setSubject(null); setNote("");
    // affichage progressif : chaque source s'ajoute dès qu'elle répond, puis le classement final remplace tout
    const stream_id = crypto.randomUUID();
    const partial: SearchResult = { query, items: [], errors: {}, refused: null };
    setRes({ ...partial });
    let unlisten = () => {};
    try {
      unlisten = await listen<Partial>("search:partial", ({ payload: p }) => {
      if (p.stream_id !== stream_id) return;
      if (p.error) partial.errors[p.source] = p.error;
      const words = query.toLowerCase().split(/\s+/).filter((w) => w.length > 1);
      const fit = (i: Item) => { const t = i.title.toLowerCase(); return words.filter((w) => t.includes(w)).length * 4 + (i.entity_type === "person" ? 2 : i.entity_type === "account" ? 1 : 0); };
      partial.items = [...partial.items, ...p.items].sort((a, b) => fit(b) - fit(a));
      setRes({ ...partial, items: partial.items, errors: { ...partial.errors } });
      });
    } catch (x) {
      console.warn("affichage progressif indisponible", x); // la recherche continue, résultat final seulement
    }
    const days = PERIODS[period];
    const date_from = days ? new Date(Date.now() - days * 864e5).toISOString().slice(0, 10) : undefined;
    try {
      const final = await api.search(query, {
        sources: selSources.length && selSources.length < sources.length ? selSources : undefined,
        entity_types: types.length ? types : undefined,
        country: country || undefined, date_from,
      }, live, stream_id);
      setRes(final);
      if (!final.refused) {
        // suivi par sujet : même sujet quelle que soit la formulation, état revérifié, changements signalés
        setSubjectBusy(true);
        subjects.track(query, context, final.items.slice(0, 30).map((i) => i.uid), live)
          .then(setSubject).catch(() => {}).finally(() => setSubjectBusy(false));
      }
    } catch (x) { setErr(String(x)); } finally { unlisten(); setBusy(false); reloadRecent(); }
  }

  const toggle = (list: string[], set: (v: string[]) => void, v: string) =>
    set(list.includes(v) ? list.filter((x) => x !== v) : [...list, v]);

  const shown = useMemo(() => {
    let items = res?.items ?? [];
    if (typeTab !== "all") items = items.filter((i) => i.entity_type === typeTab);
    if (relFilter.length) items = items.filter((i) => relFilter.includes(i.reliability));
    if (sort === "date") items = [...items].sort((a, b) => (b.date ?? "").localeCompare(a.date ?? ""));
    return items;
  }, [res, typeTab, relFilter, sort]);

  async function addAll() {
    const id = await activeCase.ensure(), items = shown.slice(0, 100);
    const before = (await cases.get(id)).nodes.length, c = await cases.addItems(id, items);
    caseChanged(id);
    setNote(`${c.nodes.length - before} ajouté(s) à la carte « ${c.name} »${shown.length > 100 ? " (100 au maximum)" : ""}.`);
  }
  async function exportCsv() {
    const path = await saveCsv(`Recherche ${res!.query}`, [["Titre", "Type", "Source", "Fiabilité", "Date", "Pays", "Extrait", "Adresse", "Collecté le"],
      ...shown.map((i) => [i.title, TYPES[i.entity_type] ?? i.entity_type, i.source, REL[i.reliability], i.date, i.country, i.snippet, i.url, i.collected_at])]);
    setNote(`Tableau enregistré : ${path}`);
  }

  const countByType = useMemo(() => {
    const m: Record<string, number> = {};
    res?.items.forEach((i) => (m[i.entity_type] = (m[i.entity_type] ?? 0) + 1));
    return m;
  }, [res]);
  const countBySource = useMemo(() => {
    const m: Record<string, number> = {};
    res?.items.forEach((i) => (m[i.source] = (m[i.source] ?? 0) + 1));
    return m;
  }, [res]);
  const activeFilters = (selSources.length < sources.length ? 1 : 0) + (types.length ? 1 : 0) + (country ? 1 : 0) + (PERIODS[period] ? 1 : 0);

  return (
    <div className="search">
      <form className="searchbar" onSubmit={(e) => { e.preventDefault(); run(); }}>
        <span className="icon">⌕</span>
        <input ref={input} value={q} onChange={(e) => setQ(e.target.value)} autoFocus
          placeholder="Organisation, domaine, marché, sujet…" />
        <kbd>Ctrl K</kbd>
        <button type="button" className={`ghost ${showFilters ? "on" : ""}`} onClick={() => setShowFilters(!showFilters)}>
          Critères{activeFilters ? ` · ${activeFilters}` : ""}
        </button>
        <button className="primary" disabled={busy || !q.trim()}>{busy ? `Recherche… ${elapsed}s` : "Chercher"}</button>
        <button type="button" className="explore" disabled={busy || !q.trim()} title="Recherche puis pivots automatiques, tout est placé sur une nouvelle carte"
          onClick={() => onExplore({ question: q.trim(), depth, maxNodes })}>Explorer en carte</button>
      </form>

      {showFilters && (
        <div className="criteria">
          <fieldset>
            <legend>Sources</legend>
            <div className="chips">
              {sources.map((s) => (
                <button type="button" key={s.name} className={`chip ${selSources.includes(s.name) ? "on" : ""}`}
                  title={`${s.license} · ${s.quota}`} onClick={() => toggle(selSources, setSelSources, s.name)}>
                  <i className={`dot ${s.reliability}`} />{s.label}{s.requires_key ? " 🔑" : ""}
                </button>
              ))}
            </div>
          </fieldset>
          <fieldset>
            <legend>Type d'entité</legend>
            <div className="chips">
              {Object.entries(TYPES).map(([k, label]) => (
                <button type="button" key={k} className={`chip ${types.includes(k) ? "on" : ""}`} onClick={() => toggle(types, setTypes, k)}>{label}</button>
              ))}
            </div>
          </fieldset>
          <div className="row">
            <label>Pays
              <select value={country} onChange={(e) => setCountry(e.target.value)}>
                {COUNTRIES.map((c) => <option key={c} value={c}>{c || "Tous"}</option>)}
              </select>
            </label>
            <label>Période
              <select value={period} onChange={(e) => setPeriod(e.target.value)}>
                {Object.keys(PERIODS).map((p) => <option key={p}>{p}</option>)}
              </select>
            </label>
            <label title="Nom de l'enquête en cours : signalé si vous revenez sur un sujet dans un autre contexte">Contexte
              <input value={context} onChange={(e) => setContext(e.target.value)} placeholder="ex. audit fournisseurs" style={{ width: 160 }} />
            </label>
            <label className="switch" title="Décoché : uniquement l'index local, sans réseau">
              <input type="checkbox" checked={live} onChange={(e) => setLive(e.target.checked)} /> Interroger les sources en direct
            </label>
            <label title="Nombre de rebonds automatiques à partir des premiers résultats">Profondeur
              <select value={depth} onChange={(e) => setDepth(Number(e.target.value))}>{[1, 2, 3].map((d) => <option key={d}>{d}</option>)}</select>
            </label>
            <label>Entités max
              <select value={maxNodes} onChange={(e) => setMaxNodes(Number(e.target.value))}>{[30, 60, 100, 150].map((d) => <option key={d}>{d}</option>)}</select>
            </label>
            {activeFilters > 0 && (
              <button type="button" className="link" onClick={() => { setSelSources(sources.map((s) => s.name)); setTypes([]); setCountry(""); setPeriod("Toutes dates"); }}>
                Réinitialiser
              </button>
            )}
          </div>
        </div>
      )}

      {err && <p className="error">{err}</p>}

      {!res && !busy && (
        <div className="empty">
          <p>Cherchez une organisation, un domaine, un marché ou un sujet.</p>
          <div className="chips">{EXAMPLES.map((e) => <button key={e} className="chip" onClick={() => run(e)}>{e}</button>)}</div>
          {recent.length > 0 && (
            <div className="recent">
              <h4>Vos questions précédentes <button className="link muted" onClick={async () => { if (await askOk("Oublier ces questions ?", `Les ${recent.length} questions affichées sont effacées. Vos dossiers sont conservés.`, "Oublier")) { for (const m of recent) await memory.forget(m.id); reloadRecent(); } }}>Tout oublier</button></h4>
              {recent.map((m) => (
                <div key={m.id} className="recent-row">
                  <button className="link" onClick={() => run(m.question)}>{m.question}</button>
                  <span className="muted">{m.kind === "explore" ? "exploration" : "recherche"} · {m.ts.slice(0, 10)} · {m.n_results} résultats</span>
                  {m.case_id && <button className="link" onClick={() => onOpenCase(m.case_id!)}>carte</button>}
                  <button className="link muted" title="Oublier cette question" onClick={() => memory.forget(m.id).then(reloadRecent)}>×</button>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {res && !res.refused && (res.previous?.length ?? 0) > 0 && (
        <div className="memory">
          <b>Déjà posée.</b>{" "}
          {res.previous!.slice(0, 3).map((m) => (
            <span key={m.id} className="mem-hit">
              {m.exact ? "Même question" : `Question proche (« ${m.question} »)`} {m.kind === "explore" ? "explorée" : "cherchée"} le {m.ts.slice(0, 10)}
              {" "}({m.age_days === 0 ? "aujourd'hui" : `il y a ${m.age_days} j`}, {m.n_results} résultats)
              {m.case_id && <button className="link" onClick={() => onOpenCase(m.case_id!)}>Ouvrir l'ancienne carte</button>}
            </span>
          ))}
          <span className="muted"> Les résultats marqués <i className="badge-new">nouveau</i> n'étaient pas encore dans votre index.</span>
          <button className="link" onClick={() => onExplore({ question: res.query, depth, maxNodes })}>Ré-explorer et comparer</button>
        </div>
      )}

      {subjectBusy && <div className="memory muted small">Vérification de l'état actuel du sujet…</div>}
      {subject && (subject.known || subject.kind === "domain") && (
        <div className={`memory subject ${subject.changes.length ? "changed" : ""}`}>
          <div>
            <b>Sujet : {subject.key}</b>{" "}
            <span className="muted">
              {subject.known ? `vu ${subject.times_seen} fois, dernière fois le ${subject.last_seen?.slice(0, 10)}` : "premier suivi"}
            </span>
          </div>
          {subject.context_changed && (
            <div className="warn small">Contexte différent : avant « {subject.previous_context} », maintenant « {context} ».</div>
          )}
          {subject.known && (subject.changes.length ? (
            <div><b>Ce qui a changé :</b><ul>{subject.changes.map((c) => <li key={c}>{c}</li>)}</ul></div>
          ) : <div className="small">Rien n'a changé depuis la dernière fois, même avec une autre formulation.</div>)}
          <div className="small">Maintenant : {subject.now}</div>
          {subject.phrasings.length > 1 && (
            <div className="muted small">Formulations : {subject.phrasings.map((p) => `« ${p} »`).join(", ")}</div>
          )}
          <div className="muted small">Source : {subject.proof}</div>
        </div>
      )}

      {res?.refused && (
        <div className="refused"><b>Hors périmètre.</b> {res.refused.reason}<br /><i>Alternative : {res.refused.alternative}</i></div>
      )}

      {res && !res.refused && (
        <>
          <div className="status">
            {Object.keys(countBySource).concat(Object.keys(res.errors)).filter((v, i, a) => a.indexOf(v) === i).map((s) => (
              <span key={s} className={`pill ${res.errors[s] ? "ko" : "ok"}`} title={res.errors[s] ?? ""}>
                <span className={`dot ${res.errors[s] ? "ko" : "ok"}`} /> {sources.find((x) => x.name === s)?.label ?? s}{res.errors[s] ? "" : ` · ${countBySource[s]}`}
              </span>
            ))}
          </div>

          <div className="toolbar">
            <div className="tabs">
              <button className={typeTab === "all" ? "on" : ""} onClick={() => setTypeTab("all")}>Tout · {res.items.length}</button>
              {Object.entries(countByType).map(([t, n]) => (
                <button key={t} className={typeTab === t ? "on" : ""} onClick={() => setTypeTab(t)}>{TYPES[t] ?? t} · {n}</button>
              ))}
            </div>
            <div className="right">
              {Object.entries(REL).map(([k, l]) => (
                <label key={k} className="mini"><input type="checkbox" checked={relFilter.includes(k)} onChange={() => toggle(relFilter, setRelFilter, k)} /> {l}</label>
              ))}
              <select value={sort} onChange={(e) => setSort(e.target.value as Sort)}>
                <option value="relevance">Pertinence</option>
                <option value="date">Plus récent</option>
              </select>
            </div>
          </div>

          {!busy && shown.length > 0 && (
            <div className="actions">
              <button onClick={() => addAll().catch((x) => setNote(String(x)))}>Tout ajouter à la carte ({Math.min(shown.length, 100)})</button>
              <CasePicker visible={visible} />
              <button onClick={() => exportCsv().catch((x) => setNote(String(x)))}>Exporter en tableau (CSV)</button>
              {note && <span className="muted">{note}</span>}
            </div>
          )}
          {busy && <p className="muted">Résultats provisoires — classement final quand toutes les sources auront répondu…</p>}
          {!busy && shown.length === 0 && (() => {
            const down = Object.entries(res?.errors ?? {}).filter(([, e]) => !/clé|key|e-mail/i.test(e)).map(([n]) => n);
            return <p className="muted">
              Aucun résultat pour ces critères.
              {down.length > 0 && <> Sources indisponibles en ce moment : {down.join(", ")} (surcharge ou délai dépassé). Réessayez dans quelques minutes.</>}
            </p>;
          })()}
          {shown.map((i) => <Result key={i.uid} showNew={(res.previous?.length ?? 0) > 0} item={i} label={sources.find((s) => s.name === i.source)?.label ?? i.source} />)}
        </>
      )}
    </div>
  );
}

function Result({ item: i, label, showNew }: { item: Item; label: string; showNew: boolean }) {
  return (
    <article>
      <header>
        <a href={i.url} target="_blank" rel="noreferrer">{i.title}</a>
        <span className={`rel ${i.reliability}`}>{REL[i.reliability]}</span>
        {showNew && !i.seen_before && <i className="badge-new">nouveau</i>}
        {showNew && i.seen_before && i.first_seen && <span className="muted small">vu depuis le {i.first_seen.slice(0, 10)}</span>}
      </header>
      {i.snippet && <p>{i.snippet}</p>}
      <footer>
        <span className="tag">{TYPES[i.entity_type] ?? i.entity_type}</span>
        <span>{label}</span>
        {i.date && <span>{i.date.slice(0, 10)}</span>}
        {i.country && <span>{i.country}</span>}
        <span className="muted">collecté le {i.collected_at.slice(0, 10)}</span>
        <AddToBoard item={i} />
        <button className="link" onClick={() => navigator.clipboard.writeText(`${i.title} — ${label}, ${i.url} (consulté le ${i.collected_at.slice(0, 10)})`)}>Copier la citation</button>
      </footer>
    </article>
  );
}

function AddToBoard({ item }: { item: Item }) {
  const [done, setDone] = useState(false);
  return (
    <button className="link" onClick={async () => {
      const id = await activeCase.ensure();
      await cases.addItem(id, item);
      caseChanged(id);
      setDone(true);
    }}>{done ? "Ajouté à la carte" : "Ajouter à la carte"}</button>
  );
}

/** Dossier qui reçoit les résultats ajoutés : c'est aussi celui qu'ouvre la carte. */
function CasePicker({ visible }: { visible: boolean }) {
  const [list, setList] = useState<CaseSummary[]>([]);
  const [id, setId] = useState(activeCase.get() ?? "");
  const reload = async () => { setId(await activeCase.ensure()); setList(await cases.list()); };
  useEffect(() => { if (visible) reload().catch(() => {}); }, [visible]);
  async function pick(v: string) {
    if (v !== "+") { activeCase.set(v); setId(v); return; }
    const n = await askText("Nouveau dossier", "Nouvelle enquête", { ok: "Créer" });
    if (n) { activeCase.set((await cases.create(n)).id); await reload(); }
  }
  return (
    <label className="muted picker">vers <select aria-label="Dossier qui reçoit les résultats" value={id} onChange={(e) => pick(e.target.value)}>
      {list.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
      <option value="+">+ Nouveau dossier…</option>
    </select></label>
  );
}
