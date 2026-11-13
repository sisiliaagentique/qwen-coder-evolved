#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod engine;

fn main() {
    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .manage(engine::Engine::default())
        .invoke_handler(tauri::generate_handler![
            engine::qce_pick_workspace,
            engine::qce_request,
            engine::qce_generate,
            engine::qce_cancel,
            engine::qce_decide,
        ])
        .build(tauri::generate_context!())
        .expect("Impossible de démarrer Qwen Coder Evolved")
        .run(|app, event| {
            if matches!(event, tauri::RunEvent::Exit) {
                engine::shutdown(app);
            }
        });
}
