//! 设置的读写。
//!
//! 与旧版 Python 完全兼容：同一个文件 `%LOCALAPPDATA%\DupChecker\settings.json`，
//! 同一套字段名和校验规则（类型不对的项回退到默认值，阈值夹到 50~95）。

use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::fs;
use std::path::PathBuf;

pub const MIN_SIZES: [u64; 5] = [0, 1024, 100 * 1024, 1024 * 1024, 10 * 1024 * 1024];
pub const KEEP_POLICIES: [&str; 4] = ["oldest", "newest", "short_name", "short_path"];
pub const THEMES: [&str; 3] = ["system", "light", "dark"];

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(default)]
pub struct Settings {
    pub folder: String,
    pub recursive: bool,
    pub hash: bool,
    pub name: bool,
    pub threshold: u32,
    pub min_size: u64,
    pub skip_system: bool,
    pub keep: String,
    pub theme: String,
    pub detail: bool,
    pub advanced: bool,
    pub geometry: String,
}

impl Default for Settings {
    fn default() -> Self {
        Settings {
            folder: String::new(),
            recursive: true,
            hash: true,
            name: true,
            threshold: 80,
            min_size: 0,
            skip_system: true,
            keep: "oldest".to_string(),
            theme: "system".to_string(),
            detail: true,
            advanced: false,
            geometry: String::new(),
        }
    }
}

impl Settings {
    /// 把不在合法范围内的值拉回默认值（与旧版 `load_settings` 的校验一致）。
    pub fn sanitized(mut self) -> Self {
        self.threshold = self.threshold.clamp(50, 95);
        if !MIN_SIZES.contains(&self.min_size) {
            self.min_size = 0;
        }
        if !KEEP_POLICIES.contains(&self.keep.as_str()) {
            self.keep = "oldest".to_string();
        }
        if !THEMES.contains(&self.theme.as_str()) {
            self.theme = "system".to_string();
        }
        self
    }
}

/// 数据目录：`%LOCALAPPDATA%\DupChecker`（取不到时退回用户目录）。
pub fn data_dir() -> PathBuf {
    let base = std::env::var_os("LOCALAPPDATA")
        .map(PathBuf::from)
        .or_else(|| std::env::var_os("USERPROFILE").map(PathBuf::from))
        .unwrap_or_else(|| PathBuf::from("."));
    base.join("DupChecker")
}

pub fn settings_path() -> PathBuf {
    data_dir().join("settings.json")
}

pub fn error_log_path() -> PathBuf {
    data_dir().join("error.log")
}

/// 读回上次的设置；读不到或者类型不对的项一律用默认值。
pub fn load() -> Settings {
    let text = match fs::read_to_string(settings_path()) {
        Ok(t) => t,
        Err(_) => return Settings::default(),
    };
    let Value::Object(map) = (match serde_json::from_str::<Value>(&text) {
        Ok(v) => v,
        Err(_) => return Settings::default(),
    }) else {
        return Settings::default();
    };
    let mut s = Settings::default();
    if let Some(Value::String(v)) = map.get("folder") {
        s.folder = v.clone();
    }
    if let Some(Value::Bool(v)) = map.get("recursive") {
        s.recursive = *v;
    }
    if let Some(Value::Bool(v)) = map.get("hash") {
        s.hash = *v;
    }
    if let Some(Value::Bool(v)) = map.get("name") {
        s.name = *v;
    }
    if let Some(Value::Number(n)) = map.get("threshold") {
        if let Some(v) = n.as_i64() {
            if (0..=1000).contains(&v) {
                s.threshold = v as u32;
            }
        }
    }
    if let Some(Value::Number(n)) = map.get("min_size") {
        if let Some(v) = n.as_u64() {
            s.min_size = v;
        }
    }
    if let Some(Value::Bool(v)) = map.get("skip_system") {
        s.skip_system = *v;
    }
    if let Some(Value::String(v)) = map.get("keep") {
        s.keep = v.clone();
    }
    if let Some(Value::String(v)) = map.get("theme") {
        s.theme = v.clone();
    }
    if let Some(Value::Bool(v)) = map.get("detail") {
        s.detail = *v;
    }
    if let Some(Value::Bool(v)) = map.get("advanced") {
        s.advanced = *v;
    }
    if let Some(Value::String(v)) = map.get("geometry") {
        s.geometry = v.clone();
    }
    s.sanitized()
}

/// 保存设置（先写临时文件再改名；存不下不算错误）。
pub fn save(settings: &Settings) {
    let path = settings_path();
    let Some(parent) = path.parent() else { return };
    if fs::create_dir_all(parent).is_err() {
        return;
    }
    let Ok(text) = serde_json::to_string_pretty(settings) else {
        return;
    };
    let tmp = path.with_extension("json.tmp");
    if fs::write(&tmp, text).is_ok() {
        let _ = fs::rename(&tmp, &path);
    }
}

/// 把一段错误信息追加到 error.log。
pub fn append_error_log(message: &str) {
    let path = error_log_path();
    if let Some(parent) = path.parent() {
        let _ = fs::create_dir_all(parent);
    }
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0);
    if let Ok(mut f) = fs::OpenOptions::new().create(true).append(true).open(&path) {
        use std::io::Write;
        let _ = writeln!(f, "[{now}] {message}\n");
    }
}
