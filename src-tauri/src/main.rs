//! 重复文件检查器 — Tauri 外壳。
//!
//! 核心逻辑在 `dupchecker-core`（扫描 / 判重 / 删除），界面在 `../src`（HTML/CSS/JS）。
//! 这里只做三件事：把核心能力暴露成命令、把进度用事件推给前端、以及 Windows 平台的小工具。

#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod settings;
mod thumbnail;
mod winutil;

use dupchecker_core::{delete_files, scan_folder, Progress, ScanError, ScanOptions, ScanResult, Stage};
use serde::{Deserialize, Serialize};
use settings::Settings;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Instant;
use tauri::{AppHandle, Emitter, Manager, State, WebviewWindow, WindowEvent};

pub struct AppState {
    pub settings: Mutex<Settings>,
    pub cancel_scan: Arc<AtomicBool>,
    /// 已经确认可以关闭窗口（跳过「关闭前询问」）
    pub closing: AtomicBool,
    /// 窗口是否已经显示过
    pub shown: AtomicBool,
    /// 系统亚克力背景是否生效（否则前端用纯色纸面）
    pub backdrop_ok: AtomicBool,
}

// ------------------------------------------------------------------ 设置

#[tauri::command]
fn get_settings(state: State<AppState>) -> Settings {
    state.settings.lock().unwrap().clone()
}

#[tauri::command]
fn save_settings(state: State<AppState>, settings: Settings) -> Settings {
    let clean = settings.sanitized();
    *state.settings.lock().unwrap() = clean.clone();
    settings::save(&clean);
    clean
}

// ------------------------------------------------------------------ 扫描

#[derive(Debug, Deserialize)]
pub struct ScanRequest {
    pub folder: String,
    pub recursive: bool,
    pub hash: bool,
    pub name: bool,
    pub threshold: f64,
    pub min_size: u64,
    pub skip_system: bool,
}

#[derive(Serialize, Clone)]
struct ScanDone {
    result: ScanResult,
    elapsed: f64,
    folder: String,
}

/// 校验扫描参数并返回绝对路径。前端先调它，确认没问题后再把界面切到扫描页、
/// 再调 start_scan —— 这样「很快扫完」时 scan-done 事件不会抢在界面就绪之前到达。
#[tauri::command]
fn validate_scan(options: ScanRequest) -> Result<String, String> {
    let (_, abs_string) = prepare_scan(&options)?;
    Ok(abs_string)
}

fn prepare_scan(options: &ScanRequest) -> Result<(ScanOptions, String), String> {
    let folder = options.folder.trim().trim_matches('"').to_string();
    if folder.is_empty() {
        return Err("请先选择要检查的文件夹。".to_string());
    }
    let path = PathBuf::from(&folder);
    if !path.is_dir() {
        return Err(format!("文件夹不存在或无法访问：\n{folder}"));
    }
    if !options.hash && !options.name {
        return Err("「内容相同」和「文件名相似」至少要打开一个。".to_string());
    }
    let abs = std::path::absolute(&path).unwrap_or(path);
    let abs_string = abs.to_string_lossy().into_owned();
    let opts = ScanOptions {
        folder: abs,
        recursive: options.recursive,
        check_hash: options.hash,
        check_name: options.name,
        threshold: options.threshold,
        min_size: options.min_size,
        skip_system: options.skip_system,
    };
    Ok((opts, abs_string))
}

#[tauri::command]
fn start_scan(app: AppHandle, state: State<AppState>, options: ScanRequest) -> Result<(), String> {
    let (opts, abs_string) = prepare_scan(&options)?;
    let cancel = state.cancel_scan.clone();
    cancel.store(false, Ordering::SeqCst);
    let done_folder = abs_string.clone();

    std::thread::spawn(move || {
        let started = Instant::now();
        let mut last = Instant::now();
        let mut last_stage: Option<Stage> = None;
        let mut progress = |p: &Progress| {
            let now = Instant::now();
            if last_stage != Some(p.stage)
                || now.duration_since(last).as_millis() > 60
                || p.stage == Stage::Done
            {
                last_stage = Some(p.stage);
                last = now;
                let _ = app.emit("scan-progress", p);
            }
        };
        let is_cancelled = {
            let c = cancel.clone();
            move || c.load(Ordering::SeqCst)
        };
        match scan_folder(&opts, &mut progress, &is_cancelled) {
            Ok(result) => {
                let _ = app.emit(
                    "scan-done",
                    ScanDone {
                        result,
                        elapsed: started.elapsed().as_secs_f64(),
                        folder: done_folder,
                    },
                );
            }
            Err(ScanError::Cancelled) => {
                let _ = app.emit("scan-cancelled", ());
            }
            Err(e) => {
                let _ = app.emit("scan-error", e.to_string());
            }
        }
    });
    Ok(())
}

#[tauri::command]
fn cancel_scan(state: State<AppState>) {
    state.cancel_scan.store(true, Ordering::SeqCst);
}

// ------------------------------------------------------------------ 删除

#[derive(Serialize, Clone)]
struct DeleteDone {
    to_trash: bool,
    result: dupchecker_core::DeleteResult,
}

#[derive(Serialize, Clone)]
struct DeleteProgress {
    done: usize,
    total: usize,
}

#[tauri::command]
fn start_delete(
    app: AppHandle,
    window: WebviewWindow,
    paths: Vec<String>,
    to_trash: bool,
) -> Result<(), String> {
    let hwnd = winutil::hwnd_of(&window);
    std::thread::spawn(move || {
        let mut last = Instant::now();
        let mut progress = |done: usize, total: usize, _path: &str| {
            let now = Instant::now();
            if now.duration_since(last).as_millis() > 100 || done == total {
                last = now;
                let _ = app.emit("delete-progress", DeleteProgress { done, total });
            }
        };
        let result = delete_files(&paths, to_trash, hwnd, &mut progress);
        let _ = app.emit("delete-done", DeleteDone { to_trash, result });
    });
    Ok(())
}

/// 勾选的文件里有多少个位于系统目录（Windows / Program Files）。
#[tauri::command]
fn count_system_paths(paths: Vec<String>) -> usize {
    paths
        .iter()
        .filter(|p| winutil::is_system_path(p))
        .count()
}

// ------------------------------------------------------------------ 文件操作

#[tauri::command]
async fn pick_folder(app: AppHandle, initial: String) -> Option<String> {
    use tauri_plugin_dialog::DialogExt;
    let start = if !initial.is_empty() && std::path::Path::new(&initial).is_dir() {
        initial
    } else {
        std::env::var("USERPROFILE").unwrap_or_default()
    };
    let picked = app
        .dialog()
        .file()
        .set_title("选择要检查的文件夹")
        .set_directory(&start)
        .blocking_pick_folder();
    picked
        .and_then(|f| f.into_path().ok())
        .map(|p| p.to_string_lossy().into_owned())
}

#[tauri::command]
fn file_type(path: String) -> String {
    winutil::file_type_name(&path)
}

#[tauri::command]
fn open_file(path: String) -> Result<(), String> {
    winutil::open_file(&path)
}

#[tauri::command]
fn reveal_in_explorer(path: String) -> Result<(), String> {
    winutil::reveal_in_explorer(&path)
}

#[tauri::command]
fn copy_text(text: String) -> Result<(), String> {
    winutil::copy_to_clipboard(&text)
}

#[tauri::command]
async fn thumbnail(path: String, size: u32) -> Option<String> {
    let side = size.clamp(32, 1024);
    tauri::async_runtime::spawn_blocking(move || thumbnail::data_url(&path, side, side))
        .await
        .ok()
        .flatten()
}

// ------------------------------------------------------------------ 窗口

#[tauri::command]
fn app_ready(window: WebviewWindow, state: State<AppState>) {
    let saved = state.settings.lock().unwrap().geometry.clone();
    winutil::apply_geometry(&window, &saved);
    if !state.shown.swap(true, Ordering::SeqCst) {
        let _ = window.show();
    }
    let _ = window.set_focus();
}

#[tauri::command]
fn request_close(window: WebviewWindow) {
    let _ = window.emit("close-requested", ());
}

/// 主题切换时同步系统亚克力/云母的明暗。
#[tauri::command]
fn set_window_theme(window: WebviewWindow, dark: bool) {
    winutil::set_dark_mode(&window, dark);
}

/// 系统亚克力背景是否可用（不可用时前端退回纯色纸面）。
#[tauri::command]
fn backdrop_supported(state: State<AppState>) -> bool {
    state.backdrop_ok.load(Ordering::SeqCst)
}

#[tauri::command]
fn finalize_close(window: WebviewWindow, state: State<AppState>) {
    {
        let mut s = state.settings.lock().unwrap();
        if let Some(geo) = winutil::geometry_string(&window) {
            s.geometry = geo;
        }
        settings::save(&s);
    }
    state.closing.store(true, Ordering::SeqCst);
    let _ = window.close();
}

#[tauri::command]
fn log_error(message: String) {
    settings::append_error_log(&message);
}

fn main() {
    let default_hook = std::panic::take_hook();
    std::panic::set_hook(Box::new(move |info| {
        settings::append_error_log(&format!("panic: {info}"));
        default_hook(info);
    }));

    winutil::set_app_user_model_id();

    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .manage(AppState {
            settings: Mutex::new(settings::load()),
            cancel_scan: Arc::new(AtomicBool::new(false)),
            closing: AtomicBool::new(false),
            shown: AtomicBool::new(false),
            backdrop_ok: AtomicBool::new(false),
        })
        .invoke_handler(tauri::generate_handler![
            get_settings,
            save_settings,
            validate_scan,
            start_scan,
            cancel_scan,
            start_delete,
            count_system_paths,
            pick_folder,
            file_type,
            open_file,
            reveal_in_explorer,
            copy_text,
            thumbnail,
            app_ready,
            request_close,
            finalize_close,
            set_window_theme,
            backdrop_supported,
            log_error,
        ])
        .setup(|app| {
            let window = app
                .get_webview_window("main")
                .expect("main window missing");
            winutil::enable_rounded_corners(&window);
            // 亚克力窗口背景（像 Arke 那样透出桌面壁纸的磨砂感）；不支持时前端自动退回纯色纸面
            let acrylic = winutil::apply_acrylic(&window);
            app.state::<AppState>()
                .backdrop_ok
                .store(acrylic, Ordering::SeqCst);
            let dark = {
                let s = app.state::<AppState>();
                let settings = s.settings.lock().unwrap();
                let want_dark = match settings.theme.as_str() {
                    "dark" => true,
                    "light" => false,
                    _ => winutil::system_prefers_dark(),
                };
                want_dark
            };
            winutil::set_dark_mode(&window, dark);

            // 关闭窗口前先问前端：后台还有任务就确认一下，顺便保存设置和窗口位置
            let w = window.clone();
            window.on_window_event(move |event| {
                if let WindowEvent::CloseRequested { api, .. } = event {
                    let state = w.state::<AppState>();
                    if state.closing.load(Ordering::SeqCst) {
                        return;
                    }
                    api.prevent_close();
                    let _ = w.emit("close-requested", ());
                }
            });

            // 兜底：前端 3 秒后还没就绪也把窗口显示出来，免得永远看不见窗口
            let fallback = window.clone();
            std::thread::spawn(move || {
                std::thread::sleep(std::time::Duration::from_secs(3));
                let state = fallback.state::<AppState>();
                if !state.shown.swap(true, Ordering::SeqCst) {
                    let _ = fallback.show();
                }
            });
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}
