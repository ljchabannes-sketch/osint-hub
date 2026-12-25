import { useEffect, useState } from "react";
import { cases, CaseSummary } from "./api";
import { askOk, askText } from "./ask";

type Sort = "recent" | "name" | "size";
type Props = {
  list: CaseSummary[]; current: string | null; busy: string;
  onOpen: (id: string) => void; onNew: () => void; onImport: (f: File | undefined) => void;
  onRemove: (ids: string[]) => Promise<void>; onRename: (id: string, name: string) => Promise<void>;
  onDuplicate: (id: string) => Promise<void>; onChange: () => Promise<unknown>; onError: (m: string) => void;
};

function ago(ts: string) {
  const d = Math.floor((Date.now() - Date.parse(ts)) / 86400000);
  return d < 1 ? "aujourd'hui" : d === 1 ? "hier" : d < 30 ? `il y a ${d} j` : ts.slice(0, 10);
}

/** Liste des dossiers : chercher, trier, épingler, renommer, copier, mettre à la corbeille (un ou plusieurs). */
export function CasesPanel({ list, current, busy, onOpen, onNew, onImport, onRemove, onRename, onDuplicate, onChange, onError }: Props) {
  const [q, setQ] = useState("");
  const [sort, setSort] = useState<Sort>(() => (localStorage.getItem("cases-sort") as Sort) || "recent");
  const [picked, setPicked] = useState<string[] | null>(null); // null : pas en mode sélection
  const [trash, setTrash] = useState<CaseSummary[]>([]);
  const [inTrash, setInTrash] = useState(false);
  const [menu, setMenu] = useState<{ x: number; y: number; c: CaseSummary } | null>(null);

  useEffect(() => { cases.trashed().then(setTrash).catch(() => {}); }, [list]);
  useEffect(() => { if (inTrash && !trash.length) setInTrash(false); }, [trash]);
  useEffect(() => {
    if (!menu) return;
    const close = () => setMenu(null), key = (e: KeyboardEvent) => e.key === "Escape" && close();
    window.addEventListener("click", close); window.addEventListener("keydown", key);
    return () => { window.removeEventListener("click", close); window.removeEventListener("keydown", key); };
  }, [menu]);

  const run = (p: Promise<unknown>) => { p.catch((x) => onError(String(x))); };
  const words = q.toLowerCase().split(/\s+/).filter(Boolean);
  const shown = (inTrash ? trash : list).filter((c) => words.every((w) => c.name.toLowerCase().includes(w)));
  if (!inTrash && sort !== "recent") {
    shown.sort((a, b) => Number(b.pinned) - Number(a.pinned) || (sort === "name" ? a.name.localeCompare(b.name, "fr", { numeric: true }) : b.nodes - a.nodes));
  }
  const chosen = (picked ?? []).filter((id) => shown.some((c) => c.id === id)); // jamais un dossier que le filtre cache
  const empty = shown.filter((c) => c.nodes === 0).map((c) => c.id);
  const toggle = (id: string) => setPicked((p) => (p!.includes(id) ? p!.filter((x) => x !== id) : [...p!, id]));
  const openMenu = (e: React.MouseEvent, c: CaseSummary) => {
    e.preventDefault(); e.stopPropagation();
    if (!inTrash && !picked) setMenu({ x: Math.min(e.clientX, window.innerWidth - 220), y: Math.min(e.clientY, window.innerHeight - 190), c });
  };
  const rename = async (c: CaseSummary) => { const n = await askText("Renommer le dossier", c.name, { ok: "Renommer" }); if (n) await onRename(c.id, n.trim()); };
  const purge = async (ids: string[] | null, what: string) => {
    if (!(await askOk(`Supprimer définitivement ${what} ?`, "Les cartes, notes et alertes liées sont effacées. C'est irréversible.", "Supprimer définitivement"))) return;
    if (ids) for (const id of ids) await cases.purge(id); else await cases.emptyTrash();
    await onChange();
  };

  return (
    <aside className="cases">
      {inTrash
        ? <div className="cases-head"><b>Corbeille</b><button className="link" onClick={() => setInTrash(false)}>Retour</button></div>
        : <button className="primary" onClick={onNew}>+ Dossier</button>}
      {(list.length > 4 || q || inTrash) && <input aria-label="Filtrer les dossiers" placeholder="Filtrer…" value={q} onChange={(e) => setQ(e.target.value)} />}
      {!inTrash && list.length > 1 && (
        <div className="cases-head">
          <select aria-label="Trier les dossiers" value={sort} onChange={(e) => { setSort(e.target.value as Sort); localStorage.setItem("cases-sort", e.target.value); }}>
            <option value="recent">Récents</option><option value="name">Nom</option><option value="size">Taille</option>
          </select>
          <button className="link" onClick={() => setPicked(picked ? null : [])}>{picked ? "Terminer" : "Sélectionner"}</button>
        </div>
      )}
      {picked && !inTrash && (
        <div className="cases-pick">
          <button className="link" onClick={() => setPicked(chosen.length === shown.length ? [] : shown.map((c) => c.id))}>{chosen.length === shown.length ? "Aucun" : "Tous"}</button>
          {empty.length > 0 && <button className="link" onClick={() => setPicked(empty)}>Vides · {empty.length}</button>}
          <button className="danger" disabled={!chosen.length} onClick={() => run(onRemove(chosen).then(() => setPicked(null)))}>Supprimer · {chosen.length}</button>
        </div>
      )}
      {inTrash && <p className="muted small">Effacés 30 jours après leur mise à la corbeille.</p>}

      <div className="cases-list">
        {shown.map((c) => (
          <div key={c.id} className={`case-row ${!inTrash && c.id === current ? "on" : ""}`} onContextMenu={(e) => openMenu(e, c)}>
            {picked && !inTrash && <input type="checkbox" aria-label={`Sélectionner ${c.name}`} checked={picked.includes(c.id)} onChange={() => toggle(c.id)} />}
            <button className="case" disabled={inTrash} title={c.name} onClick={() => (picked ? toggle(c.id) : onOpen(c.id))}>
              <span>{c.name}</span>
              <small>{c.pinned && !inTrash ? "épinglé · " : ""}{c.id === busy ? "en cours · " : ""}{c.nodes} entité{c.nodes > 1 ? "s" : ""} · {inTrash ? `supprimé ${ago(c.deleted_at!)}` : ago(c.updated_at)}</small>
              {inTrash && <span className="sr">dans la corbeille</span>}
            </button>
            {!inTrash && !picked && <button className="more" aria-label={`Actions sur ${c.name}`} aria-haspopup="menu" onClick={(e) => openMenu(e, c)}>⋯</button>}
            {inTrash && (
              <div className="trash-actions">
                <button className="link" onClick={() => run(cases.restore([c.id]).then(onChange))}>Restaurer</button>
                <button className="link danger" onClick={() => run(purge([c.id], `« ${c.name} »`))}>Effacer</button>
              </div>
            )}
          </div>
        ))}
        {shown.length === 0 && <p className="muted small">Aucun dossier à ce nom.</p>}
      </div>

      {inTrash
        ? <button className="danger" onClick={() => run(purge(null, trash.length > 1 ? `les ${trash.length} dossiers de la corbeille` : `« ${trash[0]?.name} »`))}>Vider la corbeille</button>
        : <>
          {trash.length > 0 && <button className="link cases-foot" onClick={() => { setInTrash(true); setPicked(null); setQ(""); }}>Corbeille · {trash.length}</button>}
          <label className="import">Importer un dossier…<input type="file" accept=".json,application/json" onChange={(e) => { onImport(e.target.files?.[0]); e.target.value = ""; }} /></label>
        </>}

      {menu && (
        <div className="ctx casemenu" role="menu" style={{ left: menu.x, top: menu.y }}>
          <button role="menuitem" onClick={() => run(rename(menu.c))}>Renommer…</button>
          <button role="menuitem" onClick={() => run(cases.pin(menu.c.id, !menu.c.pinned).then(onChange))}>{menu.c.pinned ? "Ne plus épingler" : "Épingler en haut"}</button>
          <button role="menuitem" onClick={() => run(onDuplicate(menu.c.id))}>Dupliquer</button>
          <button role="menuitem" className="danger" disabled={menu.c.id === busy} onClick={() => run(onRemove([menu.c.id]))}>Mettre à la corbeille</button>
        </div>
      )}
    </aside>
  );
}
