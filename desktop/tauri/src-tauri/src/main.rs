// LP Auditor desktop shell.
//
// Starts the FastAPI server (agent/api.py, built by scripts/build_server.ps1 into
// binaries/lp-auditor-server-<target>.exe) as a sidecar, opens the React UI in a window,
// and stops the server when the app exits. The UI talks to the server on
// http://127.0.0.1:8765 (see desktop/ui/src/api.ts).

// No console window next to the app in release builds.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::sync::Mutex;

use tauri::{Manager, RunEvent};
use tauri_plugin_shell::process::{CommandChild, CommandEvent};
use tauri_plugin_shell::ShellExt;

/// Must match SIDECAR_URL in desktop/ui/src/api.ts.
const SERVER_PORT: &str = "8765";

/// The running server, so the exit handler can stop it.
struct Sidecar(Mutex<Option<CommandChild>>);

fn start_server(app: &tauri::AppHandle) -> Result<CommandChild, Box<dyn std::error::Error>> {
    let (mut events, child) = app
        .shell()
        .sidecar("lp-auditor-server")?
        .env("LP_API_PORT", SERVER_PORT)
        // The server exits by itself when this app goes away and its stdin closes,
        // even if the app is killed (see exit_when_stdin_closes in agent/api.py).
        .env("LP_EXIT_ON_STDIN_EOF", "1")
        .spawn()?;

    // Drain the server output so its pipe never fills up; keep it in the debug console.
    tauri::async_runtime::spawn(async move {
        while let Some(event) = events.recv().await {
            match event {
                CommandEvent::Stdout(line) | CommandEvent::Stderr(line) => {
                    #[cfg(debug_assertions)]
                    eprintln!("[server] {}", String::from_utf8_lossy(&line).trim_end());
                    #[cfg(not(debug_assertions))]
                    let _ = line;
                }
                CommandEvent::Terminated(status) => {
                    eprintln!("[server] stopped: {:?}", status.code);
                    break;
                }
                _ => {}
            }
        }
    });
    Ok(child)
}

fn stop_server(app: &tauri::AppHandle) {
    if let Some(state) = app.try_state::<Sidecar>() {
        if let Ok(mut guard) = state.0.lock() {
            if let Some(child) = guard.take() {
                // kill() also drops our end of the server's stdin, which ends the
                // Python process that PyInstaller's one-file loader starts.
                let _ = child.kill();
            }
        }
    }
}

fn main() {
    tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .setup(|app| {
            let child = start_server(app.handle())?;
            app.manage(Sidecar(Mutex::new(Some(child))));
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("LP Auditor could not start")
        .run(|app, event| {
            if let RunEvent::Exit = event {
                stop_server(app);
            }
        });
}
