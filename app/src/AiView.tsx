import { askOk } from "./ask";
import { useEffect, useState } from "react";
import { aiApi, AiStatus, OrModel } from "./api";

const PROVIDERS: Record<string, string> = {
  auto: "Automatique (Claude → OpenRouter → Ollama)",
  claude: "Claude (clé Anthropic)",
  openrouter: "OpenRouter (clé OpenRouter)",
  ollama: "Ollama (local, hors ligne)",
  none: "Aucune IA (tri par règles, pas de synthèse)",
};
const usd = (n: number | null) => (n == null ? "variable" : `${n.toLocaleString("fr-FR", { maximumFractionDigits: 3 })} $`);

/** Catalogue OpenRouter en direct : deux listes, gratuits et payants. */
function ModelPicker({ models, value, onPick }: { models: OrModel[]; value: string; onPick: (id: string) => void }) {
  const [tab, setTab] = useState<"free" | "paid">(models.find((m) => m.id === value)?.free ? "free" : "paid");
  const [q, setQ] = useState("");
  const words = q.toLowerCase().split(/\s+/).filter(Boolean);
  const pool = models.filter((m) => m.free === (tab === "free"));
  const shown = pool.filter((m) => words.every((w) => `${m.id} ${m.name}`.toLowerCase().includes(w)));
  return (
    <div className="models">
      <div className="row">
        <button aria-pressed={tab === "free"} className={tab === "free" ? "primary" : ""} onClick={() => setTab("free")}>Gratuits ({models.filter((m) => m.free).length})</button>
        <button aria-pressed={tab === "paid"} className={tab === "paid" ? "primary" : ""} onClick={() => setTab("paid")}>Payants ({models.filter((m) => !m.free).length})</button>
        <input aria-label="Filtrer les modèles" placeholder="Filtrer : claude, mistral, qwen…" value={q} onChange={(e) => setQ(e.target.value)} />
      </div>
      <p className="muted">{tab === "free"
        ? "Sans frais, mais avec un quota (50 requêtes par jour, ou 1000 si vous avez déjà acheté au moins 10 crédits) : une enquête en utilise une dizaine ou plus. Souvent moins fiables. Certains fournisseurs gratuits peuvent conserver ou réutiliser ce que vous envoyez : évitez-les pour une enquête sensible."
        : "Facturés par OpenRouter sur votre crédit. Prix par million de jetons : ce que vous envoyez / ce que le modèle écrit."}</p>
      <div className="modellist" role="listbox" aria-label="Modèles OpenRouter">
        {shown.map((m) => (
          <button key={m.id} role="option" aria-selected={m.id === value} className={m.id === value ? "on" : ""} onClick={() => onPick(m.id)}>
            <span>{m.name}<small>{m.id}</small></span>
            <span className="muted">{m.free ? "gratuit" : `${usd(m.in)} / ${usd(m.out)}`}</span>
          </button>
        ))}
        {shown.length === 0 && <p className="muted">Aucun modèle ne correspond.</p>}
      </div>
    </div>
  );
}

export function AiView() {
  const [st, setSt] = useState<AiStatus | null>(null);
  const [orKey, setOrKey] = useState("");
  const [claudeKey, setClaudeKey] = useState("");
  const [firms, setFirms] = useState("");
  const [orModel, setOrModel] = useState("");
  const [orInfo, setOrInfo] = useState<Awaited<ReturnType<typeof aiApi.openrouterKey>>>(null);
  const [orModels, setOrModels] = useState<OrModel[] | null>(null);
  const [orErr, setOrErr] = useState("");
  const [test, setTest] = useState<{ ok: boolean; provider: string | null; message: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");

  const reload = async () => {
    const s = await aiApi.status();
    setSt(s); setOrModel(s.settings.openrouter_model);
    if (s.keys.openrouter) aiApi.openrouterKey().then(setOrInfo).catch(() => setOrInfo(null));
    else setOrInfo(null);
  };
  useEffect(() => { reload(); }, []);

  async function loadModels() {
    setBusy(true); setOrErr("");
    try { setOrModels(await aiApi.openrouterModels()); }
    catch (e) { setOrErr(`Liste indisponible : ${String(e)}`); }
    finally { setBusy(false); }
  }
  async function saveModel(id: string) {
    if (!id.trim()) return;
    const s = await aiApi.set({ openrouter_model: id });
    setSt(s); setOrModel(s.settings.openrouter_model); setMsg(`Modèle enregistré : ${s.settings.openrouter_model}`);
  }
  async function saveKey(name: string, value: string, clear: () => void) {
    if (!value.trim()) return;
    await aiApi.setKey(name, value.trim());
    clear(); setMsg("Clé enregistrée dans le trousseau du système."); reload();
  }
  async function removeKey(name: "anthropic" | "openrouter") {
    if (!(await askOk("Supprimer cette clé ?", "Elle est retirée du trousseau du système."))) return;
    await aiApi.deleteKey(name).catch(() => {});
    setMsg("Clé supprimée."); reload();
  }
  async function runTest(provider?: string) {
    setBusy(true); setTest(null);
    try { setTest(await aiApi.test(provider)); } finally { setBusy(false); }
  }

  if (!st) return <p className="muted">Chargement…</p>;
  return (
    <div className="aiview">
      <h2>IA et clés</h2>
      <p className="muted">
        L'IA trie les pistes pendant l'exploration et rédige les synthèses sourcées. Les clés sont stockées dans le
        trousseau de votre système, jamais dans un fichier ; les appels partent directement de votre machine vers le
        fournisseur choisi. Les données envoyées : la question et les métadonnées publiques collectées.
      </p>

      <section className="card">
        <h3>Fournisseur utilisé</h3>
        <select value={st.settings.provider} onChange={(e) => aiApi.set({ provider: e.target.value }).then(setSt)}>
          {Object.entries(PROVIDERS).map(([k, l]) => <option key={k} value={k}>{l}</option>)}
        </select>
        <p>Actif maintenant : <b>{st.provider ?? "aucun"}</b></p>
        <button disabled={busy} onClick={() => runTest()}>{busy ? "Test…" : "Tester"}</button>
        {test && <p className={test.ok ? "ok" : "error"}>{test.ok ? "Fonctionne" : "Échec"} · {test.provider ?? ""} — {test.message}</p>}
      </section>

      <section className="card">
        <h3>OpenRouter</h3>
        <p className="muted">Une seule clé pour des centaines de modèles (Claude, GPT, Mistral, Llama…). Créez-la sur openrouter.ai, rubrique Keys.</p>
        <div className="row">
          <span>Clé : {st.keys.openrouter ? <b className="ok">enregistrée</b> : <span className="muted">aucune</span>}</span>
          <input type="password" placeholder="sk-or-…" value={orKey} onChange={(e) => setOrKey(e.target.value)} />
          <button onClick={() => saveKey("openrouter", orKey, () => setOrKey(""))}>Enregistrer</button>
          {st.keys.openrouter && <button className="danger" onClick={() => removeKey("openrouter")}>Supprimer</button>}
        </div>
        {orInfo && (
          <p className="muted">
            {orInfo.label ? `« ${orInfo.label} » · ` : ""}consommé : {orInfo.usage?.toFixed(2) ?? "?"} $
            {orInfo.limit != null ? ` · limite ${orInfo.limit} $ · reste ${orInfo.limit_remaining?.toFixed(2)} $` : " · sans limite"}
            {orInfo.is_free_tier ? " · offre gratuite" : ""}
            {orInfo.free_model_daily_requests ? ` · modèles gratuits : ${orInfo.free_model_daily_requests.remaining} requêtes restantes aujourd'hui sur ${orInfo.free_model_daily_requests.limit}` : ""}
          </p>
        )}
        <div className="row">
          <span>Modèle</span>
          <input aria-label="Identifiant du modèle OpenRouter" value={orModel} onChange={(e) => setOrModel(e.target.value)} style={{ minWidth: 320 }} />
          <button onClick={() => saveModel(orModel)}>Enregistrer</button>
          {st.keys.openrouter && <button disabled={busy} onClick={() => runTest("openrouter")}>Tester OpenRouter</button>}
          {!orModels && <button disabled={busy} onClick={loadModels}>Voir les modèles gratuits et payants</button>}
        </div>
        {orErr && <p className="error">{orErr}</p>}
        {orModels && <ModelPicker models={orModels} value={st.settings.openrouter_model} onPick={saveModel} />}
      </section>

      <section className="card">
        <h3>Claude (Anthropic)</h3>
        <p className="muted">Clé créée sur console.anthropic.com. Prioritaire en mode automatique.</p>
        <div className="row">
          <span>Clé : {st.keys.claude ? <b className="ok">enregistrée</b> : <span className="muted">aucune</span>}</span>
          <input type="password" placeholder="sk-ant-…" value={claudeKey} onChange={(e) => setClaudeKey(e.target.value)} />
          <button onClick={() => saveKey("anthropic", claudeKey, () => setClaudeKey(""))}>Enregistrer</button>
          {st.keys.claude && <button className="danger" onClick={() => removeKey("anthropic")}>Supprimer</button>}
        </div>
      </section>

      <section className="card">
        <h3>Ollama (local)</h3>
        {st.ollama_models.length === 0 ? (
          <p className="muted">Ollama ne répond pas sur cette machine. Installez-le depuis ollama.com pour une IA 100 % hors ligne.</p>
        ) : (
          <div className="row">
            <span>Modèle</span>
            <select value={st.settings.ollama_model} onChange={(e) => aiApi.set({ ollama_model: e.target.value }).then(setSt)}>
              <option value="">Automatique</option>
              {st.ollama_models.map((m) => <option key={m}>{m}</option>)}
            </select>
            <button disabled={busy} onClick={() => runTest("ollama")}>Tester Ollama</button>
          </div>
        )}
      </section>
      <section className="card">
        <h3>Autres clés d'outils</h3>
        <p className="muted">NASA FIRMS (feux détectés par satellite) : clé gratuite sur firms.modaps.eosdis.nasa.gov/api/map_key.</p>
        <div className="row">
          <input type="password" placeholder="clé FIRMS" value={firms} onChange={(e) => setFirms(e.target.value)} />
          <button onClick={() => saveKey("firms", firms, () => setFirms(""))}>Enregistrer</button>
        </div>
      </section>
      {msg && <p className="muted">{msg}</p>}
    </div>
  );
}
