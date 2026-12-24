//! EXL3 Companion's tray icon: what the model is doing, and Open, Chat, Start/Stop and Quit.
//!
//! It shows what the service on 127.0.0.1:8097 says and asks it to make changes. Only starting and quitting the service
//! itself go through the exl3-companion command (EXL3_COMPANION_COMMAND, else the one next to this program). Where there
//! is no tray, as on stock GNOME, it exits quietly.

mod api;
mod icon;

use api::{Api, Error};
use ksni::blocking::TrayMethods;
use ksni::menu::{MenuItem, StandardItem};
use serde_json::{Value, json};
use std::fs::{DirBuilder, File, OpenOptions, Permissions};
use std::io::{Seek, Write};
use std::os::unix::fs::{DirBuilderExt, OpenOptionsExt, PermissionsExt};
use std::path::{Path, PathBuf};
use std::process::{Command, ExitCode, Stdio};
use std::sync::Mutex;
use std::sync::mpsc::{self, RecvTimeoutError, Sender};
use std::thread;
use std::time::{Duration, Instant};

/// Each check can make the service ask the container engine, so don't check often
const POLL_ACTIVE: Duration = Duration::from_secs(5);
const POLL_QUIET: Duration = Duration::from_secs(15);
const POLL_APPS: Duration = Duration::from_secs(30);
/// How long the desktop's tray may be gone, as while it restarts. After a logout it stays gone, and the next
/// `exl3-companion open` has to be able to start a new icon.
const OFFLINE_LIMIT: Duration = Duration::from_secs(30);

#[derive(Clone, Copy, Debug, PartialEq)]
enum Action {
    Open,
    Chat,
    Start,
    Stop,
    Quit,
}

/// What the menu shows
#[derive(Clone, Debug, Default, PartialEq)]
struct View {
    online: bool,
    /// The usage bar's state: off, loading, idle, reading, generating or error
    state: String,
    model: Option<String>,
    detail: Option<String>,
    /// Requests that stopping the model would cut off
    requests: u64,
    /// Downloads and other tasks that quitting would cut off too
    tasks: u64,
    chat_url: Option<String>,
    /// While Quit is at work
    quitting: bool,
}

fn count(n: u64, what: &str) -> String {
    format!("{n} {what}{}", if n == 1 { "" } else { "s" })
}

impl View {
    /// What the service says now.
    fn ask(api: &Api, chat_url: Option<String>) -> Result<Self, Error> {
        let view = Self::new(&api.get("/api/usage/bar")?, chat_url);
        let jobs = api.get("/api/jobs")?;
        let running = |j: &&Value| matches!(j["state"].as_str(), Some("queued" | "running"));
        let tasks = jobs["jobs"].as_array().map_or(0, |jobs| jobs.iter().filter(running).count());
        Ok(View { tasks: tasks as u64, ..view })
    }

    fn new(bar: &Value, chat_url: Option<String>) -> Self {
        let number = |pointer: &str| bar.pointer(pointer).and_then(Value::as_f64);
        let state = bar["state"].as_str().unwrap_or("off").to_string();
        let mut detail = Vec::new();
        if !matches!(state.as_str(), "off" | "error") {
            if let Some(speed) = number("/speed/now_tps") {
                detail.push(format!("{speed:.0} tok/s"));
            }
            if let (Some(used), Some(total)) = (number("/gpu/vram_used_mib"), number("/gpu/vram_total_mib")) {
                detail.push(format!("{:.1}/{:.1} GB", used / 1024.0, total / 1024.0));
            }
        }
        View {
            online: true,
            requests: match state.as_str() {
                // The proxy may know of a request before the model server lists it
                "reading" | "generating" => (number("/speed/jobs").unwrap_or(0.0) as u64).max(1),
                _ => 0,
            },
            model: bar.pointer("/model/name").and_then(Value::as_str).map(str::to_string),
            detail: (!detail.is_empty()).then(|| detail.join(" · ")),
            state,
            chat_url,
            tasks: 0,
            quitting: false,
        }
    }

    fn status(&self) -> String {
        let model = self.model.as_deref().unwrap_or("Model");
        let what = match self.state.as_str() {
            _ if self.quitting => "Stopping".to_string(),
            _ if !self.online => "Not running".to_string(),
            "off" => "Server off".to_string(),
            "loading" => format!("{model} loading"),
            "error" => format!("{model} failed"),
            _ => format!("{model} running"),
        };
        format!("EXL3 · {what}")
    }

    fn model_is_up(&self) -> bool {
        self.online && matches!(self.state.as_str(), "idle" | "reading" | "generating")
    }

    /// What quitting would cut off
    fn work(&self) -> Option<String> {
        let parts = [(self.requests, "request"), (self.tasks, "task")];
        let parts: Vec<String> = parts.into_iter().filter(|p| p.0 > 0).map(|(n, what)| count(n, what)).collect();
        (!parts.is_empty()).then(|| parts.join(" and "))
    }

    /// Whether quitting would cut off more than this view told the user.
    fn hides(&self, now: &View) -> bool {
        now.requests > self.requests || now.tasks > self.tasks
    }

    /// Every line of the menu. None can't be clicked; an empty label is a separator.
    fn lines(&self) -> Vec<(String, Option<Action>)> {
        let mut lines = vec![(self.status(), None)];
        lines.extend(self.detail.clone().map(|d| (d, None)));
        lines.push((String::new(), None));
        if self.quitting {
            return lines;
        }
        lines.push(("Open EXL3".into(), Some(Action::Open)));
        if self.chat_url.is_some() {
            lines.push(("Open Chat".into(), Some(Action::Chat)));
        }
        if self.model_is_up() {
            let cuts = if self.requests > 0 { format!(" (interrupts {})", count(self.requests, "request")) } else { String::new() };
            lines.push((format!("Stop model{cuts}"), Some(Action::Stop)));
        } else if self.online && self.state != "loading" {
            lines.push(("Start model".into(), Some(Action::Start)));
        }
        lines.push((String::new(), None));
        let cuts = self.work().map(|work| format!(" (interrupts {work})")).unwrap_or_default();
        lines.push((format!("Quit EXL3{cuts}"), Some(Action::Quit)));
        lines
    }
}

struct Tray {
    view: View,
    actions: Sender<Action>,
    icons: Vec<ksni::Icon>,
    /// Since when the desktop has had no tray
    offline_since: Mutex<Option<Instant>>,
}

impl ksni::Tray for Tray {
    fn id(&self) -> String {
        "exl3-companion".into()
    }
    fn title(&self) -> String {
        "EXL3 Companion".into()
    }
    /// The picture itself, because an AppImage's icon isn't in the icon theme
    fn icon_pixmap(&self) -> Vec<ksni::Icon> {
        self.icons.clone()
    }
    fn tool_tip(&self) -> ksni::ToolTip {
        ksni::ToolTip {
            title: self.view.status(),
            description: self.view.detail.clone().unwrap_or_default(),
            ..Default::default()
        }
    }
    fn watcher_online(&self) {
        *self.offline_since.lock().unwrap() = None;
    }
    fn watcher_offline(&self, _reason: ksni::OfflineReason) -> bool {
        self.offline_since.lock().unwrap().get_or_insert_with(Instant::now);
        true
    }
    fn activate(&mut self, _x: i32, _y: i32) {
        let _ = self.actions.send(Action::Open);
    }
    fn menu(&self) -> Vec<MenuItem<Self>> {
        self.view
            .lines()
            .into_iter()
            .map(|(label, action)| {
                if label.is_empty() {
                    return MenuItem::Separator;
                }
                StandardItem {
                    label: label.replace('_', "__"), // a single one marks a keyboard shortcut
                    enabled: action.is_some(),
                    activate: Box::new(move |tray: &mut Self| {
                        if let Some(action) = action {
                            let _ = tray.actions.send(action); // the main thread does the work
                        }
                    }),
                    ..Default::default()
                }
                .into()
            })
            .collect()
    }
}

/// http://127.0.0.1:<port> or http://localhost:<port>, and nothing else: http://127.0.0.1:80@evil.example starts the same way
fn is_local(url: &str) -> bool {
    let port = url.strip_prefix("http://127.0.0.1:").or_else(|| url.strip_prefix("http://localhost:"));
    port.is_some_and(|p| p.bytes().all(|b| b.is_ascii_digit()) && p.parse::<u16>().is_ok_and(|n| n > 0))
}

/// Only a web address on this computer goes to xdg-open.
fn chat_url(apps: &Value) -> Option<String> {
    let chat = apps["apps"].as_array()?.iter().find(|a| a["id"] == "open-webui")?;
    let can_open = chat["actions"].as_array().is_some_and(|a| a.iter().any(|x| x == "open"));
    let url = chat["url"].as_str()?;
    (can_open && is_local(url)).then(|| url.to_string())
}

/// The model to start: the last one that started and is still downloaded, else the recommended one if it is. The service
/// lists the latest jobs first.
fn model_to_start(jobs: &Value, models: &Value) -> Option<String> {
    let models: Vec<&Value> = models["models"].as_array()?.iter().filter(|m| m["downloaded"] == true).collect();
    let started = |j: &&Value| j["kind"] == "start_model" && j["state"] == "succeeded";
    let last = jobs["jobs"].as_array().into_iter().flatten().filter(started);
    let last = last.filter_map(|j| models.iter().find(|m| m["id"] == j["target"])).next();
    let best = || models.iter().find(|m| m["recommended"] == true);
    last.or_else(best)?["id"].as_str().map(str::to_string)
}

/// Returns false if the user has to choose or confirm something, which takes the page.
fn start_model(api: &Api) -> Result<bool, Error> {
    let Some(id) = model_to_start(&api.get("/api/jobs")?, &api.get("/api/models")?) else {
        return Ok(false);
    };
    settled(api.post(&format!("/api/models/{id}/start"), &json!({})))
}

/// The menu says so when requests would be cut off, so clicking it was the confirmation.
fn stop_model(api: &Api, view: &View) -> Result<bool, Error> {
    let confirm: &[&str] = if view.requests > 0 { &["requests_in_flight"] } else { &[] };
    settled(api.post("/api/models/stop", &json!({ "confirm": confirm })))
}

fn settled(answer: Result<Value, Error>) -> Result<bool, Error> {
    match answer {
        Err(Error::Refused(code, _)) if code == "needs_confirm" => Ok(false),
        other => other.map(|_| true),
    }
}

/// Run a program without waiting for it; the thread is there to collect its exit status.
fn launch(program: &Path, args: &[&str]) {
    let child = Command::new(program)
        .args(args)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn();
    match child {
        Ok(mut child) => drop(thread::spawn(move || child.wait())),
        Err(e) => eprintln!("exl3-tray: {}: {e}", program.display()),
    }
}

fn open(address: &str) {
    launch(Path::new("xdg-open"), &[address]);
}

fn notify(message: &str) {
    launch(Path::new("notify-send"), &["--app-name=EXL3 Companion", "EXL3 Companion", message]);
}

fn launcher() -> PathBuf {
    std::env::var_os("EXL3_COMPANION_COMMAND").map(PathBuf::from).unwrap_or_else(|| {
        let own = std::env::current_exe().unwrap_or_default();
        own.with_file_name("exl3-companion")
    })
}

/// Holds the lock while this process lives. The launcher reads the process ID from the file. None: another one runs.
fn only_instance(state_dir: &Path) -> std::io::Result<Option<File>> {
    DirBuilder::new().recursive(true).mode(0o700).create(state_dir)?;
    std::fs::set_permissions(state_dir, Permissions::from_mode(0o700))?; // it may be older than this rule
    let mut file = OpenOptions::new()
        .mode(0o600)
        .create(true)
        .write(true)
        .truncate(false)
        .open(state_dir.join("tray.lock"))?;
    if file.try_lock().is_err() {
        return Ok(None);
    }
    file.set_len(0)?;
    file.rewind()?;
    writeln!(file, "{}", std::process::id())?;
    Ok(Some(file))
}

fn run() -> Result<(), String> {
    let home = std::env::var_os("HOME").ok_or("HOME isn't set")?;
    let api = Api {
        // Always 8097; the variable is for tests
        port: std::env::var("EXL3_COMPANION_TEST_PORT").ok().and_then(|p| p.parse().ok()).unwrap_or(8097),
        state_dir: Path::new(&home).join(".local/state/exl3-rdna4"),
    };
    let Some(_lock) = only_instance(&api.state_dir).map_err(|e| e.to_string())? else {
        return Ok(());
    };
    let (sender, actions) = mpsc::channel();
    let tray = Tray { view: View::default(), actions: sender, icons: icon::icons(), offline_since: Mutex::new(None) };
    let handle = match tray.spawn() {
        Ok(handle) => handle,
        Err(e) => {
            eprintln!("exl3-tray: no tray here ({e}); the app menu opens EXL3 Companion");
            return Ok(());
        }
    };

    let mut view;
    let mut chat = None;
    let mut chat_checked: Option<Instant> = None;
    loop {
        match View::ask(&api, None) {
            Ok(now) => {
                if chat_checked.is_none_or(|t| t.elapsed() >= POLL_APPS) {
                    chat = api.get("/api/apps").ok().as_ref().and_then(chat_url);
                    chat_checked = Some(Instant::now());
                }
                view = View { chat_url: chat.clone(), ..now };
            }
            Err(_) => {
                view = View::default();
                chat_checked = None;
            }
        }
        let offline = handle.update(|tray| {
            tray.view = view.clone();
            *tray.offline_since.lock().unwrap()
        });
        match offline {
            None => return Ok(()), // the tray service ended
            Some(Some(since)) if since.elapsed() > OFFLINE_LIMIT => return Ok(()),
            _ => {}
        }
        let quiet = matches!(view.state.as_str(), "" | "off" | "error");
        let action = match actions.recv_timeout(if quiet { POLL_QUIET } else { POLL_ACTIVE }) {
            Ok(action) => action,
            Err(RecvTimeoutError::Timeout) => continue,
            Err(RecvTimeoutError::Disconnected) => return Ok(()),
        };
        let done = match action {
            Action::Open if view.online => {
                open(&api.page());
                Ok(true)
            }
            Action::Open => {
                launch(&launcher(), &["open"]); // starts the service first
                Ok(true)
            }
            Action::Chat => {
                view.chat_url.iter().for_each(|url| open(url));
                Ok(true)
            }
            Action::Start => start_model(&api),
            Action::Stop => stop_model(&api, &view),
            Action::Quit => {
                // The menu showed what was running up to 15 seconds ago, or longer if it stayed open
                if let Ok(now) = View::ask(&api, view.chat_url.clone()) {
                    if view.hides(&now) {
                        notify(&format!("Still running: {}. Choose Quit EXL3 again to stop anyway.", now.work().unwrap_or_default()));
                        continue; // the menu says so from now on
                    }
                    view = now;
                }
                view.quitting = true;
                handle.update(|tray| tray.view = view.clone());
                let command = if view.online { &["stop", "--all"][..] } else { &["stop"][..] };
                // It ends this process as its last step. If something couldn't be stopped, it says so and we stay.
                let stopped = Command::new(launcher()).args(command).stdin(Stdio::null()).status();
                if stopped.is_ok_and(|s| s.success()) {
                    return Ok(());
                }
                Ok(true)
            }
        };
        match done {
            Ok(true) => {}
            Ok(false) => open(&api.page()),
            Err(e) => notify(&e.to_string()),
        }
    }
}

fn main() -> ExitCode {
    match run() {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            eprintln!("exl3-tray: {e}");
            ExitCode::FAILURE
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn bar(state: &str) -> Value {
        json!({
            "state": state,
            "speed": {"now_tps": 141.8, "last_tps": 138.2, "jobs": 2, "prefill_pct": null},
            "gpu": {"vram_used_mib": 14541, "vram_total_mib": 16304},
            "model": {"id": "qwen4-256k", "name": "Qwen4 35B"},
        })
    }

    fn labels(view: &View) -> Vec<String> {
        view.lines().into_iter().map(|l| l.0).filter(|l| !l.is_empty()).collect()
    }

    #[test]
    fn menu_while_generating() {
        let view = View::new(&bar("generating"), Some("http://127.0.0.1:3080".into()));
        assert_eq!(
            labels(&view),
            [
                "EXL3 · Qwen4 35B running",
                "142 tok/s · 14.2/15.9 GB",
                "Open EXL3",
                "Open Chat",
                "Stop model (interrupts 2 requests)",
                "Quit EXL3 (interrupts 2 requests)",
            ]
        );
        assert_eq!(view.lines()[0].1, None, "the status can't be clicked");
    }

    #[test]
    fn quitting_says_what_it_cuts_off() {
        let quit = |requests, tasks| labels(&View { requests, tasks, ..View::new(&bar("idle"), None) }).pop().unwrap();
        assert_eq!(quit(0, 0), "Quit EXL3");
        assert_eq!(quit(0, 1), "Quit EXL3 (interrupts 1 task)");
        assert_eq!(quit(1, 2), "Quit EXL3 (interrupts 1 request and 2 tasks)");
        let shown = View { requests: 1, tasks: 0, ..View::default() };
        for (requests, tasks, more) in [(0, 0, false), (1, 0, false), (2, 0, true), (0, 1, true)] {
            assert_eq!(shown.hides(&View { requests, tasks, ..View::default() }), more, "{requests} {tasks}");
        }
    }

    #[test]
    fn asks_for_running_tasks_too() {
        let jobs = json!({"jobs": [{"state": "running"}, {"state": "queued"}, {"state": "succeeded"}, {"state": "failed"}]});
        let (api, server) = api::tests::serve(vec![(200, bar("generating")), (200, jobs)]);
        let view = View::ask(&api, None).unwrap();
        assert_eq!((view.requests, view.tasks, view.online), (2, 2, true));
        server.join().unwrap();
        assert!(View::ask(&api, None).is_err(), "nobody is there: it isn't known to be idle");
    }

    #[test]
    fn menu_in_other_states() {
        let mut idle = bar("idle");
        idle["speed"] = json!({"now_tps": null, "jobs": 0});
        let view = View::new(&idle, None);
        assert_eq!(
            labels(&view),
            ["EXL3 · Qwen4 35B running", "14.2/15.9 GB", "Open EXL3", "Stop model", "Quit EXL3"]
        );
        let off = json!({"state": "off", "speed": {}, "gpu": {"vram_used_mib": 60, "vram_total_mib": 16304}, "model": null});
        let view = View::new(&off, None);
        assert_eq!(labels(&view), ["EXL3 · Server off", "Open EXL3", "Start model", "Quit EXL3"]);
        assert_eq!(labels(&View::new(&bar("loading"), None))[0], "EXL3 · Qwen4 35B loading");
        assert!(!labels(&View::new(&bar("loading"), None)).iter().any(|l| l.contains(" model")));
        assert_eq!(labels(&View::new(&bar("error"), None))[..2], ["EXL3 · Qwen4 35B failed", "Open EXL3"]);
        assert_eq!(labels(&View::default()), ["EXL3 · Not running", "Open EXL3", "Quit EXL3"]);
        let quitting = View { quitting: true, ..View::new(&off, None) };
        assert_eq!(labels(&quitting), ["EXL3 · Stopping"]);
        // Anything unexpected must not crash the tray
        assert_eq!(View::new(&json!([1]), None).status(), "EXL3 · Server off");
    }

    #[test]
    fn menu_clicks_reach_the_main_thread() {
        let (sender, actions) = mpsc::channel();
        let view = View { model: Some("my_model".into()), ..View::new(&bar("idle"), None) };
        let mut tray = Tray { view, actions: sender, icons: Vec::new(), offline_since: Mutex::new(None) };
        let mut seen = Vec::new();
        for item in ksni::Tray::menu(&tray) {
            if let MenuItem::Standard(item) = item {
                seen.push(item.label.clone());
                (item.activate)(&mut tray);
            }
        }
        assert_eq!(seen[0], "EXL3 · my__model running");
        assert_eq!(actions.try_iter().collect::<Vec<_>>(), [Action::Open, Action::Stop, Action::Quit]);
    }

    #[test]
    fn chat_opens_only_local_pages() {
        let app = |url: &str, actions: Value| json!({"apps": [{"id": "executor"}, {"id": "open-webui", "url": url, "actions": actions}]});
        let running = json!(["open", "stop"]);
        assert_eq!(chat_url(&app("http://127.0.0.1:3080", running.clone())).as_deref(), Some("http://127.0.0.1:3080"));
        assert_eq!(chat_url(&app("http://127.0.0.1:3080", json!(["start"]))), None);
        assert_eq!(chat_url(&app("http://localhost:3080", running.clone())).as_deref(), Some("http://localhost:3080"));
        for bad in [
            "file:///etc/passwd", "https://127.0.0.1:3080", "http://127.0.0.1:", "http://127.0.0.1:0", "http://127.0.0.1:99999",
            "http://127.0.0.1:3080@evil.example", "http://127.0.0.1:x@evil.example", "http://127.0.0.1:3080/#c=x", "http://127.0.0.1:+80",
            "http://127.0.0.1.evil.example:80", "http://user@127.0.0.1:3080", " http://127.0.0.1:3080",
        ] {
            assert_eq!(chat_url(&app(bad, running.clone())), None, "{bad}");
        }
        assert_eq!(chat_url(&json!({})), None);
    }

    #[test]
    fn picks_the_last_model_then_the_recommended_one() {
        let models = json!({"models": [
            {"id": "a", "recommended": true, "downloaded": true}, {"id": "b", "recommended": false, "downloaded": true},
            {"id": "deleted", "recommended": false, "downloaded": false}]});
        let job = |kind: &str, target: &str, state: &str| json!({"kind": kind, "target": target, "state": state});
        let jobs = json!({"jobs": [
            job("stop_model", "a", "succeeded"), job("start_model", "a", "failed"), job("start_model", "a", "cancelled"),
            job("start_model", "deleted", "succeeded"), job("start_model", "gone", "succeeded"),
            job("start_model", "b", "succeeded"), job("start_model", "a", "succeeded")]});
        assert_eq!(model_to_start(&jobs, &models).as_deref(), Some("b"));
        assert_eq!(model_to_start(&json!({"jobs": [job("start_model", "b", "failed")]}), &models).as_deref(), Some("a"));
        let nothing = json!({"models": [{"id": "a", "recommended": true, "downloaded": false}]});
        assert_eq!(model_to_start(&json!({"jobs": []}), &nothing), None);
    }

    #[test]
    fn questions_go_to_the_page() {
        let question = json!({"error": {"code": "needs_confirm", "message": "Undervolted"}});
        let models = json!({"models": [{"id": "a", "recommended": true, "downloaded": true}]});
        let (api, server) = api::tests::serve(vec![
            (200, json!({"jobs": []})),
            (200, models),
            (409, question.clone()),
            (409, question),
            (202, json!({"job_id": "x"})),
        ]);
        assert!(!start_model(&api).unwrap());
        assert!(!stop_model(&api, &View::new(&json!({"state": "idle"}), None)).unwrap());
        assert!(stop_model(&api, &View::new(&bar("generating"), None)).unwrap());
        let requests = server.join().unwrap();
        assert!(requests[2].starts_with("POST /api/models/a/start "));
        assert!(requests[3].ends_with("{\"confirm\":[]}"));
        assert!(requests[4].ends_with("{\"confirm\":[\"requests_in_flight\"]}"));
    }

    #[test]
    fn one_instance() {
        let folder = std::env::temp_dir().join(format!("exl3-tray-lock-{}", std::process::id()));
        std::fs::create_dir(&folder).unwrap();
        std::fs::set_permissions(&folder, Permissions::from_mode(0o755)).unwrap();
        let first = only_instance(&folder).unwrap();
        assert!(first.is_some());
        let mode = |path: &Path| std::fs::metadata(path).unwrap().permissions().mode() & 0o777;
        assert_eq!((mode(&folder), mode(&folder.join("tray.lock"))), (0o700, 0o600));
        assert!(only_instance(&folder).unwrap().is_none());
        assert_eq!(std::fs::read_to_string(folder.join("tray.lock")).unwrap(), format!("{}\n", std::process::id()));
        drop(first);
        assert!(only_instance(&folder).unwrap().is_some());
        std::fs::remove_dir_all(folder).unwrap();
    }
}
