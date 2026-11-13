use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::HashMap;
use std::io::{BufRead, BufReader, Read, Write};
use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::{Arc, Mutex};
use tauri::{ipc::Channel, path::BaseDirectory, AppHandle, Manager, State};
use tauri_plugin_dialog::DialogExt;

const WORKER_ERROR: &str = "Le moteur local a interrompu la requête.";
const MAX_REQUEST: usize = 320_000;
const MAX_FRAME: u64 = 2_000_000;
const MAX_COMMENT: usize = 500;

#[derive(Clone)]
struct Workspace {
    id: String,
    label: String,
    root: PathBuf,
    device: u64,
    inode: u64,
}

#[derive(Serialize)]
pub struct WorkspaceInfo {
    id: String,
    label: String,
}

type Process = Arc<Mutex<Child>>;

type Inputs = Arc<Mutex<HashMap<String, ChildStdin>>>;

#[derive(Default)]
pub struct Engine {
    workspaces: Mutex<HashMap<String, Workspace>>,
    active: Arc<Mutex<Option<(String, Process)>>>,
    /// Entrée standard des générations en mode édition : les décisions humaines y sont écrites.
    inputs: Inputs,
}

#[derive(Serialize, Deserialize, Default, Clone, Copy, PartialEq)]
#[serde(rename_all = "snake_case")]
pub enum AgentMode {
    #[default]
    Read,
    Edit,
}

#[derive(Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
enum Role {
    User,
    Assistant,
}

#[derive(Serialize, Deserialize)]
pub struct Message {
    role: Role,
    content: String,
}

#[derive(Serialize, Deserialize)]
#[serde(tag = "op", rename_all = "snake_case", deny_unknown_fields)]
pub enum Operation {
    Status,
    Reports,
    List {
        path: String,
    },
    Read {
        path: String,
        line: u32,
    },
    Search {
        query: String,
    },
    Git,
    Chat {
        messages: Vec<Message>,
    },
    Agent {
        question: String,
        #[serde(default)]
        mode: AgentMode,
        #[serde(default)]
        commands: bool,
    },
    Changes,
    Undo {
        session: String,
    },
}

impl Operation {
    fn needs_workspace(&self) -> bool {
        matches!(
            self,
            Self::List { .. }
                | Self::Read { .. }
                | Self::Search { .. }
                | Self::Git
                | Self::Agent { .. }
                | Self::Changes
                | Self::Undo { .. }
        )
    }

    fn is_interactive(&self) -> bool {
        matches!(
            self,
            Self::Agent {
                mode: AgentMode::Edit,
                ..
            }
        )
    }

    fn is_generation(&self) -> bool {
        matches!(self, Self::Chat { .. } | Self::Agent { .. })
    }
}

#[tauri::command]
pub async fn qce_pick_workspace(app: AppHandle) -> Result<Option<WorkspaceInfo>, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let Some(selection) = app
            .dialog()
            .file()
            .set_title("Ouvrir un dossier de travail")
            .blocking_pick_folder()
        else {
            return Ok(None);
        };
        let root = selection
            .into_path()
            .ok()
            .and_then(|path| path.canonicalize().ok())
            .filter(|path| path.is_dir())
            .ok_or("Ce dossier n’est pas accessible.")?;
        let metadata = root
            .metadata()
            .map_err(|_| "Ce dossier n’est pas accessible.")?;
        let engine = app.state::<Engine>();
        let mut workspaces = engine.workspaces.lock().map_err(|_| WORKER_ERROR)?;
        if let Some(item) = workspaces.values().find(|item| {
            item.root == root && item.inode == metadata.ino() && item.device == metadata.dev()
        }) {
            return Ok(Some(WorkspaceInfo {
                id: item.id.clone(),
                label: item.label.clone(),
            }));
        }
        let id = format!("dossier-{}", workspaces.len() + 1);
        let label = root.file_name().map_or_else(
            || root.to_string_lossy().into_owned(),
            |name| name.to_string_lossy().into_owned(),
        );
        workspaces.insert(
            id.clone(),
            Workspace {
                id: id.clone(),
                label: label.clone(),
                root,
                device: metadata.dev(),
                inode: metadata.ino(),
            },
        );
        Ok(Some(WorkspaceInfo { id, label }))
    })
    .await
    .map_err(|_| WORKER_ERROR)?
}

#[tauri::command]
pub async fn qce_request(
    app: AppHandle,
    operation: Operation,
    workspace_id: Option<String>,
) -> Result<Value, String> {
    if operation.is_generation() {
        return Err("Session de génération invalide.".into());
    }
    request(app, operation, workspace_id, None, None).await
}

#[tauri::command]
pub async fn qce_generate(
    app: AppHandle,
    operation: Operation,
    workspace_id: Option<String>,
    run_id: String,
    events: Channel<Value>,
) -> Result<Value, String> {
    if !operation.is_generation() {
        return Err("Session de génération invalide.".into());
    }
    request(app, operation, workspace_id, Some(run_id), Some(events)).await
}

async fn request(
    app: AppHandle,
    operation: Operation,
    workspace_id: Option<String>,
    run_id: Option<String>,
    events: Option<Channel<Value>>,
) -> Result<Value, String> {
    let engine = app.state::<Engine>();
    let mut request = serde_json::to_value(&operation).map_err(|_| WORKER_ERROR)?;
    request["v"] = json!(1);
    if let Some(id) = &run_id {
        if id.len() > 64
            || id.is_empty()
            || !id.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-')
        {
            return Err("Identifiant de génération invalide.".into());
        }
        request["run_id"] = json!(id);
    }
    if operation.needs_workspace() {
        let workspaces = engine.workspaces.lock().map_err(|_| WORKER_ERROR)?;
        let workspace = workspace_id
            .and_then(|id| workspaces.get(&id))
            .ok_or("Ouvre un dossier depuis le sélecteur macOS.")?;
        request["root"] = json!(workspace
            .root
            .to_str()
            .ok_or("Chemin du dossier illisible.")?);
        request["device"] = json!(workspace.device);
        request["inode"] = json!(workspace.inode);
    }
    let input = serde_json::to_vec(&request).map_err(|_| WORKER_ERROR)?;
    if input.len() > MAX_REQUEST {
        return Err("La conversation est trop volumineuse pour cette requête.".into());
    }
    let worker = if tauri::is_dev() {
        Path::new(env!("CARGO_MANIFEST_DIR")).join("../bridge/worker.py")
    } else {
        app.path()
            .resolve("engine/worker.py", BaseDirectory::Resource)
            .map_err(|_| "Le moteur Python est absent du bundle.")?
    };
    let active = Arc::clone(&engine.active);
    let inputs = operation
        .is_interactive()
        .then(|| Arc::clone(&engine.inputs));
    tauri::async_runtime::spawn_blocking(move || {
        execute(&worker, &input, active, inputs, run_id, events)
    })
    .await
    .map_err(|_| WORKER_ERROR)?
}

fn execute(
    worker: &Path,
    input: &[u8],
    active: Arc<Mutex<Option<(String, Process)>>>,
    inputs: Option<Inputs>,
    run_id: Option<String>,
    events: Option<Channel<Value>>,
) -> Result<Value, String> {
    let python = [
        "/opt/homebrew/bin/python3",
        "/usr/local/bin/python3",
        "/usr/bin/python3",
    ]
    .into_iter()
    .find(|path| Path::new(path).is_file())
    .ok_or("Python 3.11 ou plus récent est nécessaire pour le moteur local.")?;
    if !worker.is_file() {
        return Err("Le moteur Python est absent du bundle.".into());
    }
    let mut slot = if run_id.is_some() {
        let slot = active.lock().map_err(|_| WORKER_ERROR)?;
        if slot.is_some() {
            return Err("Une réponse locale est déjà en cours.".into());
        }
        Some(slot)
    } else {
        None
    };
    let mut child = Command::new(python)
        .arg("-I")
        .arg("-B")
        .arg(worker)
        .current_dir(worker.parent().ok_or(WORKER_ERROR)?)
        .env("PATH", "/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|_| "Impossible de démarrer Python.")?;
    let stdin = child.stdin.take().expect("stdin réservé");
    let stdout = child.stdout.take().expect("stdout réservé");
    let child = Arc::new(Mutex::new(child));
    if let (Some(slot), Some(id)) = (&mut slot, &run_id) {
        **slot = Some((id.clone(), Arc::clone(&child)));
    }
    drop(slot);

    let result = send_request(
        stdin,
        input,
        events.as_ref(),
        inputs.as_ref(),
        run_id.as_deref(),
    )
    .and_then(|()| exchange(stdout, events.as_ref()));
    if let (Some(map), Some(id)) = (&inputs, &run_id) {
        if let Ok(mut map) = map.lock() {
            map.remove(id); // ferme stdin : toute validation ultérieure vaut refus côté moteur
        }
    }
    if let Ok(mut process) = child.lock() {
        // Le protocole ne prévoit aucun travail après la dernière trame.
        if result.is_err() {
            let _ = process.kill();
        }
        let _ = process.wait();
    }
    if let Some(id) = &run_id {
        if let Ok(mut slot) = active.lock() {
            if slot.as_ref().is_some_and(|(current, _)| current == id) {
                *slot = None;
            }
        }
    }
    result
}

fn send_request(
    mut stdin: ChildStdin,
    input: &[u8],
    events: Option<&Channel<Value>>,
    inputs: Option<&Inputs>,
    run_id: Option<&str>,
) -> Result<(), String> {
    if let Some(channel) = events {
        channel
            .send(json!({ "kind": "started" }))
            .map_err(|_| WORKER_ERROR)?;
    }
    // Une requête par ligne. En mode édition, stdin reste ouvert pour les décisions humaines.
    stdin.write_all(input).map_err(|_| WORKER_ERROR)?;
    stdin.write_all(b"\n").map_err(|_| WORKER_ERROR)?;
    stdin.flush().map_err(|_| WORKER_ERROR)?;
    if let (Some(map), Some(id)) = (inputs, run_id) {
        map.lock()
            .map_err(|_| WORKER_ERROR)?
            .insert(id.to_owned(), stdin);
    }
    Ok(())
}

fn exchange(stdout: impl Read, events: Option<&Channel<Value>>) -> Result<Value, String> {
    let mut reader = BufReader::new(stdout);
    loop {
        let mut line = Vec::new();
        let n = reader
            .by_ref()
            .take(MAX_FRAME)
            .read_until(b'\n', &mut line)
            .map_err(|_| WORKER_ERROR)?;
        if n == 0 || n as u64 == MAX_FRAME {
            return Err(WORKER_ERROR.into());
        }
        let mut frame: Value = serde_json::from_slice(&line).map_err(|_| WORKER_ERROR)?;
        if frame["v"] != 1 {
            return Err("Version du moteur local incompatible.".into());
        }
        match frame["kind"].as_str() {
            Some("result") => return Ok(frame["data"].take()),
            Some("error") => return Err(frame["message"].as_str().unwrap_or(WORKER_ERROR).into()),
            Some("delta" | "tool" | "approval") => {
                let channel = events.ok_or(WORKER_ERROR)?;
                channel.send(frame).map_err(|_| WORKER_ERROR)?;
            }
            _ => return Err(WORKER_ERROR.into()),
        }
    }
}

fn cancel(engine: &Engine, run_id: Option<&str>) {
    let child = engine.active.lock().ok().and_then(|active| {
        active
            .as_ref()
            .filter(|(id, _)| run_id.is_none_or(|expected| id == expected))
            .map(|(_, child)| Arc::clone(child))
    });
    if let Some(child) = child {
        if let Ok(mut process) = child.lock() {
            let _ = process.kill();
        }
    }
}

/// Transmet la décision humaine (appliquer / refuser, commentaire facultatif) pour une demande de validation.
#[tauri::command]
pub fn qce_decide(
    engine: State<'_, Engine>,
    run_id: String,
    id: u32,
    approve: bool,
    comment: String,
) -> Result<(), String> {
    if comment.chars().count() > MAX_COMMENT {
        return Err("Commentaire trop long (500 caractères au maximum).".into());
    }
    let mut inputs = engine.inputs.lock().map_err(|_| WORKER_ERROR)?;
    let stdin = inputs
        .get_mut(&run_id)
        .ok_or("Aucune validation en attente pour cette génération.")?;
    let mut line = serde_json::to_vec(
        &json!({ "v": 1, "kind": "decision", "id": id, "approve": approve, "comment": comment }),
    )
    .map_err(|_| WORKER_ERROR)?;
    line.push(b'\n');
    stdin
        .write_all(&line)
        .and_then(|()| stdin.flush())
        .map_err(|_| WORKER_ERROR.into())
}

#[tauri::command]
pub fn qce_cancel(engine: State<'_, Engine>, run_id: String) {
    cancel(&engine, Some(&run_id));
}

pub fn shutdown(app: &AppHandle) {
    cancel(&app.state::<Engine>(), None);
}
