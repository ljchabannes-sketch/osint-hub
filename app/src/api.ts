import { invoke } from "@tauri-apps/api/core";

export type Item = {
  uid: string; source: string; title: string; url: string; snippet: string; entity_type: string;
  date: string | null; country: string | null; reliability: "official" | "community" | "unverified";
  collected_at: string; score: number; first_seen?: string | null; seen_before?: boolean;
};
export type MemoryHit = { id: number; ts: string; age_days: number; kind: "search" | "explore"; question: string; similarity: number; exact: boolean; case_id: string | null; n_results: number };
export type SearchResult = {
  query: string; items: Item[]; errors: Record<string, string>; refused: { reason: string; alternative: string } | null;
  started_at?: string; previous?: MemoryHit[];
};
export type Source = { name: string; label: string; homepage: string; license: string; reliability: string; quota: string; requires_key: boolean; status: { ok: boolean | null; last_error: string | null; calls: number } };
export type AuditEntry = { id: number; ts: string; action: string; query: string; sources: string[]; result_count: number; outcome: string };
export type Filters = { sources?: string[]; entity_types?: string[]; country?: string; date_from?: string; date_to?: string };

/** Appel JSON-RPC vers le sidecar Python, relayé par le cœur Rust. */
export function rpc<T>(method: string, params: Record<string, unknown> = {}): Promise<T> {
  return invoke<T>("rpc", { method, params });
}

export const api = {
  search: (query: string, filters: Filters = {}, live = true, stream_id?: string) =>
    rpc<SearchResult>("search", { query, filters, live, stream_id }),
  sources: () => rpc<Source[]>("sources"),
  checkSource: (name: string) => rpc<boolean>("check_source", { name }),
  audit: () => rpc<AuditEntry[]>("audit_log", { limit: 500 }),
  clearAudit: () => rpc<boolean>("clear_audit"),
  stats: () => rpc<{ items: number; retention_days: number }>("stats"),
  setRetention: (days: number) => rpc<number>("set_retention", { days }),
  wipe: () => rpc<boolean>("wipe"),
  setSecret: (name: string, value: string) => invoke<void>("set_secret", { name, value }),
};

export type GNode = Omit<Item, "uid" | "title" | "entity_type" | "score"> & {
  id: string; type: string; label: string; source_id: string; note: string; x: number; y: number;
};
export type GEdge = { id: string; source: string; target: string; label: string; origin: "source" | "manual" | "suggested"; evidence_url?: string; note?: string };
export type CaseDiff = { previous_case_id: string; previous_date: string; previous_question: string; new: string[]; gone: string[]; kept: number };
export type Case = { id: string; name: string; created_at: string; updated_at: string; nodes: GNode[]; edges: GEdge[]; summary?: string | null; diff?: CaseDiff | null };
export type CaseSummary = { id: string; name: string; updated_at: string; nodes: number; edges: number; pinned: boolean; deleted_at: string | null };
export type PivotOut = { nodes: GNode[]; edges: GEdge[]; refused: { reason: string; alternative: string } | null };

export const cases = {
  list: () => rpc<CaseSummary[]>("case_list"),
  create: (name: string) => rpc<Case>("case_create", { name }),
  get: (id: string) => rpc<Case>("case_get", { id }),
  save: (id: string, nodes: GNode[], edges: GEdge[], name?: string) => rpc<Case>("case_save", { id, nodes, edges, name }),
  /** Corbeille : récupérable pendant 30 jours. `purge` et `emptyTrash` sont définitifs. */
  trash: (ids: string[]) => rpc<boolean>("case_trash", { ids }),
  restore: (ids: string[]) => rpc<boolean>("case_restore", { ids }),
  trashed: () => rpc<CaseSummary[]>("case_list", { trash: true }),
  purge: (id: string) => rpc<boolean>("case_delete", { id }),
  emptyTrash: () => rpc<number>("case_empty_trash"),
  rename: (id: string, name: string) => rpc<boolean>("case_rename", { id, name }),
  pin: (id: string, on: boolean) => rpc<boolean>("case_pin", { id, on }),
  duplicate: (id: string) => rpc<Case>("case_duplicate", { id }),
  merge: (id: string, nodes: GNode[], edges: GEdge[]) => rpc<Case>("case_merge", { id, nodes, edges }),
  markdown: (id: string) => rpc<string>("case_export_markdown", { id }),
  exportFile: (id: string, fmt: "html" | "md" | "json") => rpc<string>("case_export", { id, fmt }),
  importJson: (text: string) => rpc<Case>("case_import", { text }),
  addItems: (id: string, items: Item[]) => rpc<Case>("case_add_items", { id, items }),
  addItem: (id: string, item: Item) => rpc<Case>("case_add_item", { id, item }),
  pivots: (node: GNode) => rpc<{ id: string; label: string }[]>("pivots", { node }),
  pivot: (node: GNode, pivot_id: string) => rpc<PivotOut>("pivot", { node, pivot_id }),
};

/** Arrête une exploration ou une réponse de l'assistant en cours. */
export const cancelJob = (stream_id: string) => rpc<boolean>("cancel", { stream_id });
export const saveCsv = (name: string, rows: (string | null)[][]) => rpc<string>("save_csv", { name, rows });

/** Dossier actif, partagé entre la recherche (« Ajouter à la carte ») et la carte. */
export const activeCase = {
  get: () => localStorage.getItem("activeCase"),
  set: (id: string) => { localStorage.setItem("activeCase", id); window.dispatchEvent(new Event("active-case")); },
  async ensure(): Promise<string> {
    const id = this.get();
    const list = await cases.list();
    if (id && list.some((c) => c.id === id)) return id;
    const c = list[0] ?? (await cases.create("Nouvelle enquête"));
    this.set(c.id);
    return c.id;
  },
};

export type ExploreProgress = { stream_id: string; case_id: string; message: string; nodes: GNode[]; edges: GEdge[]; count: number };
export const explore = {
  run: (question: string, stream_id: string, depth = 2, max_nodes = 60, use_ai = true) =>
    rpc<{ case?: Case; refused: { reason: string; alternative: string } | null; ai?: string | null; cancelled?: boolean }>("explore", { question, depth, max_nodes, use_ai, stream_id }),
  aiStatus: () => rpc<{ provider: string | null; ollama_models: string[] }>("ai_status"),
};

export type SubjectTrack = {
  key: string; kind: "domain" | "topic"; known: boolean; times_seen: number; phrasings: string[];
  now: string; checked: boolean; before: string | null; last_seen: string | null; proof: string; changes: string[];
  previous_context: string | null; context_changed: boolean;
};
export const subjects = {
  track: (question: string, context: string, result_uids: string[], live: boolean) => rpc<SubjectTrack>("subject_track", { question, context, result_uids, live }),
};

export const memory = {
  similar: (question: string, kind?: string) => rpc<MemoryHit[]>("memory_similar", { question, kind }),
  recent: (limit = 20) => rpc<{ id: number; ts: string; kind: string; question: string; case_id: string | null; n_results: number }[]>("memory_recent", { limit }),
  forget: (id: number) => rpc<boolean>("memory_forget", { id }),
};

export type AiStatus = {
  provider: string | null; ollama_models: string[];
  settings: { provider: string; openrouter_model: string; ollama_model: string };
  keys: { claude: boolean; openrouter: boolean };
};
/** Prix en dollars par million de jetons ; null = variable. */
export type OrModel = { id: string; name: string; context: number; in: number | null; out: number | null; free: boolean };
export const aiApi = {
  status: () => rpc<AiStatus>("ai_status"),
  set: (p: { provider?: string; openrouter_model?: string; ollama_model?: string }) => rpc<AiStatus>("ai_set", p),
  test: (provider?: string) => rpc<{ ok: boolean; provider: string | null; message: string }>("ai_test", { provider }),
  openrouterKey: () => rpc<{ label?: string; usage?: number; limit?: number | null; limit_remaining?: number | null; is_free_tier?: boolean; free_model_daily_requests?: { used: number; limit: number; remaining: number } } | null>("openrouter_key_info"),
  openrouterModels: () => rpc<OrModel[]>("openrouter_models"),
  setKey: (name: string, value: string) => invoke<void>("set_secret", { name, value }),
  deleteKey: (name: "anthropic" | "openrouter") => invoke<void>("delete_secret", { name }),
};

export const links = {
  find: (case_id: string, deep = true) => rpc<{ edges: GEdge[]; ai: string | null }>("find_links", { case_id, deep }),
};
export type Watch = { id: number; question: string; case_id: string | null; interval_hours: number; enabled: boolean; last_run: string | null; next_run: string; last_error: string | null; running: boolean };
export type Alert = { id: number; watch_id: number; ts: string; case_id: string; question: string; n_new: number; n_gone: number; new_labels: string[]; gone_labels: string[]; read: boolean };
export const watch = {
  list: () => rpc<Watch[]>("watch_list"),
  add: (question: string, interval_hours = 168, case_id?: string | null) => rpc<Watch>("watch_add", { question, interval_hours, case_id }),
  update: (id: number, p: { enabled?: boolean; interval_hours?: number }) => rpc<Watch>("watch_update", { id, ...p }),
  remove: (id: number) => rpc<boolean>("watch_remove", { id }),
  runNow: (id: number) => rpc<{ watch: Watch; alert: Alert | null }>("watch_run_now", { id }),
  alerts: (unread_only = false) => rpc<{ alerts: Alert[]; unread: number }>("alerts", { unread_only }),
  read: (id?: number) => rpc<number>("alerts_read", { id }),
  removeAlerts: (id?: number) => rpc<boolean>("alerts_remove", { id }),
};
export type ChatMsg = { role: "user" | "assistant"; content: string };
export type ChatSuggestion = { type: "explore" | "add_to_map" | "find_links" | "watch"; label: string; query: string; ref: string; item?: Item };
export type ChatStep = { tool: string; query: string; count: number; purpose?: string; refused?: boolean; error?: string; running?: boolean; detail?: string; seconds?: number };
export type ChatLive = { stream_id: string; steps: ChatStep[]; phase: string; thought: string; draft: string };
export type ChatOut = { cancelled?: boolean; map?: string | null; map_ignored?: string | null; refs?: Record<string, { node?: string; url?: string; title: string }>; reply: string; steps: ChatStep[]; suggestions: ChatSuggestion[]; provider: string | null; results: Item[] };
export const chatApi = { warm: () => rpc<boolean>("chat_warm"), send: (messages: ChatMsg[], case_id: string | null, stream_id: string, deep: boolean) => rpc<ChatOut>("chat", { messages, case_id, stream_id, deep }) };
/** Signale aux vues qu'un dossier a été modifié ailleurs (chat, surveillance). */
export const caseChanged = (id: string) => window.dispatchEvent(new CustomEvent("case-changed", { detail: id }));
