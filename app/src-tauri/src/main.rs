// Cœur Rust : lance le sidecar Python, relaie le JSON-RPC, gère le trousseau du système.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use serde_json::{json, Value};
use std::collections::HashMap;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Arc;
use tauri::{AppHandle, Emitter, State};
use tokio::io::{AsyncBufReadExt, AsyncWriteExt, BufReader};
use tokio::process::{Child, ChildStdin, Command};
use tokio::sync::{oneshot, Mutex};

const KEYRING_SERVICE: &str = "osint-hub";

type Pending = Arc<Mutex<HashMap<u64, oneshot::Sender<Value>>>>;

struct Sidecar {
    _child: Child,
    stdin: ChildStdin,
    pending: Pending,
}

struct AppState {
    sidecar: Mutex<Option<Sidecar>>,
    next_id: AtomicU64,
}

/// En dev : `uv run` dans ../../sidecar. En release : binaire empaqueté (phase 6).
/// Surcharge possible via OSINT_HUB_SIDECAR="programme arg1 arg2".
///
/// Une tâche lit stdout en continu : les réponses (avec `id`) sont rendues à l'appel qui attend,
/// les notifications (sans `id`, ex. `search.partial`) sont relayées au front comme événements Tauri.
fn sidecar_command() -> Result<(String, Vec<String>), String> {
    // Priorité : variable OSINT_HUB_SIDECAR, sinon en développement `uv run`, sinon l'exécutable
    // autonome installé à côté de l'application (externalBin de Tauri).
    Ok(match std::env::var("OSINT_HUB_SIDECAR") {
        Ok(c) => {
            let mut p = c.split_whitespace().map(String::from);
            (p.next().ok_or("commande sidecar vide")?, p.collect())
        }
        Err(_) if cfg!(debug_assertions) => (
            "uv".into(),
            ["run", "--project", "../../sidecar", "osint-hub", "serve"].map(String::from).to_vec(),
        ),
        Err(_) => {
            let dir = std::env::current_exe().map_err(|e| e.to_string())?;
            let name = if cfg!(windows) { "osint-hub-sidecar.exe" } else { "osint-hub-sidecar" };
            let bin = dir.parent().ok_or("dossier de l'application introuvable")?.join(name);
            (bin.to_string_lossy().into_owned(), vec!["serve".into()])
        }
    })
}

fn spawn_sidecar(app: AppHandle) -> Result<Sidecar, String> {
    let (prog, args) = sidecar_command()?;
    let cmdline = format!("{prog} {}", args.join(" "));
    let mut command = Command::new(&prog);
    #[cfg(windows)]
    command.creation_flags(0x0800_0000); // CREATE_NO_WINDOW : pas de console pour le moteur
    let mut child = command
        .args(&args)
        .stdin(std::process::Stdio::piped())
        .stdout(std::process::Stdio::piped())
        .kill_on_drop(true)
        .spawn()
        .map_err(|e| format!("impossible de lancer le sidecar ({cmdline}) : {e}"))?;
    let stdout = child.stdout.take().unwrap();
    let pending: Pending = Arc::default();
    let reader_pending = pending.clone();
    tauri::async_runtime::spawn(async move {
        let mut lines = BufReader::new(stdout).lines();
        while let Ok(Some(line)) = lines.next_line().await {
            let Ok(msg) = serde_json::from_str::<Value>(&line) else { continue };
            match msg.get("id").and_then(Value::as_u64) {
                Some(id) => {
                    if let Some(tx) = reader_pending.lock().await.remove(&id) {
                        let _ = tx.send(msg);
                    }
                }
                None => {
                    // Tauri refuse le point dans un nom d'événement : search.partial → search:partial
                    let method = msg["method"].as_str().unwrap_or("").replace('.', ":");
                    let _ = app.emit(&method, msg["params"].clone());
                }
            }
        }
        // sidecar terminé : on libère les appels en attente (leurs émetteurs sont abandonnés)
        reader_pending.lock().await.clear();
    });
    Ok(Sidecar { stdin: child.stdin.take().unwrap(), pending, _child: child })
}

#[tauri::command]
async fn rpc(app: AppHandle, state: State<'_, AppState>, method: String, params: Value) -> Result<Value, String> {
    let id = state.next_id.fetch_add(1, Ordering::SeqCst);
    let (tx, rx) = oneshot::channel();
    {
        // le verrou ne couvre que l'écriture : plusieurs appels peuvent attendre leur réponse en parallèle
        let mut guard = state.sidecar.lock().await;
        if guard.is_none() {
            *guard = Some(spawn_sidecar(app)?);
        }
        let sc = guard.as_mut().unwrap();
        sc.pending.lock().await.insert(id, tx);
        let req = json!({"jsonrpc": "2.0", "id": id, "method": method, "params": params});
        let write = async {
            sc.stdin.write_all(format!("{req}\n").as_bytes()).await?;
            sc.stdin.flush().await
        };
        if let Err(e) = write.await {
            *guard = None; // relancé au prochain appel
            return Err(format!("sidecar indisponible : {e}"));
        }
    }
    let resp = rx.await.map_err(|_| {
        "le sidecar s'est arrêté pendant la requête".to_string()
    })?;
    match resp.get("error") {
        Some(err) => Err(err["message"].as_str().unwrap_or("erreur").to_string()),
        None => Ok(resp["result"].clone()),
    }
}

#[tauri::command]
fn set_secret(name: String, value: String) -> Result<(), String> {
    keyring::Entry::new(KEYRING_SERVICE, &name)
        .and_then(|e| e.set_password(&value))
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn delete_secret(name: String) -> Result<(), String> {
    keyring::Entry::new(KEYRING_SERVICE, &name)
        .and_then(|e| e.delete_credential())
        .map_err(|e| e.to_string())
}

/// WebKitGTK avec le pilote NVIDIA laisse parfois des zones blanches non redessinées (rendu DMABUF).
/// On prend alors son autre mode d'affichage, sauf si l'utilisateur a déjà choisi.
#[cfg(target_os = "linux")]
fn avoid_blank_areas() {
    const VAR: &str = "WEBKIT_DISABLE_DMABUF_RENDERER";
    if std::env::var_os(VAR).is_none() && std::path::Path::new("/proc/driver/nvidia/version").exists() {
        std::env::set_var(VAR, "1");
    }
}

/// `osint-hub tui`, `osint-hub search …` : le moteur prend la main dans le terminal, sans ouvrir de fenêtre.
#[cfg(unix)]
fn terminal_command() {
    use std::os::unix::process::CommandExt;
    let args: Vec<_> = std::env::args_os().skip(1).collect();
    let known = ["tui", "search", "sources", "audit", "help", "--help", "-h", "--version"];
    let Some(first) = args.first().and_then(|a| a.to_str()).filter(|a| known.contains(a)) else { return };
    let args = if first == "help" { vec!["--help".into()] } else { args };
    let error = match sidecar_command() {
        Ok((prog, mut base)) => {
            base.pop(); // « serve »
            std::process::Command::new(prog).args(base).args(args).exec().to_string() // ne revient qu'en cas d'échec
        }
        Err(e) => e,
    };
    eprintln!("impossible de lancer le moteur : {error}");
    std::process::exit(1);
}

fn main() {
    #[cfg(unix)]
    terminal_command();
    #[cfg(target_os = "linux")]
    avoid_blank_areas(); // avant tout autre fil d'exécution et avant la création de la fenêtre
    tauri::Builder::default()
        .plugin(tauri_plugin_opener::init())
        .manage(AppState { sidecar: Mutex::new(None), next_id: AtomicU64::new(1) })
        .invoke_handler(tauri::generate_handler![rpc, set_secret, delete_secret])
        .run(tauri::generate_context!())
        .expect("erreur au lancement d'OSINT Hub");
}
