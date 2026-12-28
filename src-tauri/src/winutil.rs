//! Windows 平台相关的小工具：窗口外观、显示器/窗口位置、文件操作、剪贴板、注册表类型名。

use raw_window_handle::{HasWindowHandle, RawWindowHandle};
use std::collections::HashMap;
use std::path::Path;
use std::sync::{Mutex, OnceLock};
use tauri::{PhysicalPosition, PhysicalSize, WebviewWindow};

/// 取顶层窗口的 HWND（给系统对话框 / SHFileOperationW 当父窗口）。
pub fn hwnd_of(window: &WebviewWindow) -> Option<isize> {
    let handle = window.window_handle().ok()?;
    match handle.as_raw() {
        RawWindowHandle::Win32(w) => Some(w.hwnd.get() as isize),
        _ => None,
    }
}

/// 让任务栏显示程序自己的图标，并且不和 python.exe 混在一组。
pub fn set_app_user_model_id() {
    use windows_sys::Win32::UI::Shell::SetCurrentProcessExplicitAppUserModelID;
    let id: Vec<u16> = "DupChecker.Application.1\0".encode_utf16().collect();
    unsafe {
        SetCurrentProcessExplicitAppUserModelID(id.as_ptr());
    }
}

/// Win11 圆角窗口（DWMWCA_WINDOW_CORNER_PREFERENCE，老系统自动忽略）。
pub fn enable_rounded_corners(window: &WebviewWindow) {
    use windows_sys::Win32::Graphics::Dwm::DwmSetWindowAttribute;
    if let Some(hwnd) = hwnd_of(window) {
        let pref: i32 = 2; // DWMWCP_ROUND
        unsafe {
            DwmSetWindowAttribute(
                hwnd as _,
                33, // DWMWA_WINDOW_CORNER_PREFERENCE
                &pref as *const i32 as *const _,
                std::mem::size_of::<i32>() as u32,
            );
        }
    }
}

/// 深色模式下让系统亚克力/云母底色也切成深色（DWMWA_USE_IMMERSIVE_DARK_MODE）。
pub fn set_dark_mode(window: &WebviewWindow, dark: bool) {
    use windows_sys::Win32::Graphics::Dwm::DwmSetWindowAttribute;
    if let Some(hwnd) = hwnd_of(window) {
        let value: i32 = if dark { 1 } else { 0 };
        unsafe {
            DwmSetWindowAttribute(
                hwnd as _,
                20, // DWMWA_USE_IMMERSIVE_DARK_MODE
                &value as *const i32 as *const _,
                std::mem::size_of::<i32>() as u32,
            );
        }
    }
}

/// 给窗口套上系统亚克力（Win11 22H2+ 用 DWM 原生 transient 背景，Win10 1809+ 退回
/// SetWindowCompositionAttribute）。返回是否成功；失败时前端会改用纯色纸面。
pub fn apply_acrylic(window: &WebviewWindow) -> bool {
    window_vibrancy::apply_acrylic(window, None).is_ok()
}

/// 系统是否启用了深色模式（注册表 AppsUseLightTheme == 0）。
pub fn system_prefers_dark() -> bool {
    use winreg::enums::{HKEY_CURRENT_USER, KEY_READ};
    use winreg::RegKey;
    let value = RegKey::predef(HKEY_CURRENT_USER)
        .open_subkey_with_flags(
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            KEY_READ,
        )
        .and_then(|k| k.get_value::<u32, _>("AppsUseLightTheme"));
    matches!(value, Ok(0))
}

// ------------------------------------------------------------------ 显示器 / 窗口位置

fn monitor_work_area() -> (i32, i32, i32, i32) {
    use windows_sys::Win32::Foundation::POINT;
    use windows_sys::Win32::Graphics::Gdi::{
        GetMonitorInfoW, MonitorFromPoint, MONITORINFO, MONITOR_DEFAULTTOPRIMARY,
    };
    use windows_sys::Win32::UI::WindowsAndMessaging::GetCursorPos;
    unsafe {
        let mut point = POINT { x: 0, y: 0 };
        GetCursorPos(&mut point);
        let monitor = MonitorFromPoint(point, MONITOR_DEFAULTTOPRIMARY);
        let mut info: MONITORINFO = std::mem::zeroed();
        info.cbSize = std::mem::size_of::<MONITORINFO>() as u32;
        if !monitor.is_null() && GetMonitorInfoW(monitor, &mut info) != 0 {
            let work = info.rcWork;
            return (
                work.left,
                work.top,
                work.right - work.left,
                work.bottom - work.top,
            );
        }
        (
            0,
            0,
            primary_screen_size().0,
            primary_screen_size().1,
        )
    }
}

fn primary_screen_size() -> (i32, i32) {
    use windows_sys::Win32::UI::WindowsAndMessaging::GetSystemMetrics;
    unsafe { (GetSystemMetrics(0), GetSystemMetrics(1)) }
}

/// 这块窗口区域是不是有一大半落在某台显示器里（上次的窗口位置还用不用得上）。
fn rect_on_a_monitor(x: i32, y: i32, width: i32, height: i32) -> bool {
    use windows_sys::Win32::Foundation::RECT;
    use windows_sys::Win32::Graphics::Gdi::{
        GetMonitorInfoW, MonitorFromRect, MONITORINFO, MONITOR_DEFAULTTONEAREST,
    };
    unsafe {
        let rect = RECT {
            left: x,
            top: y,
            right: x + width,
            bottom: y + height,
        };
        let monitor = MonitorFromRect(&rect, MONITOR_DEFAULTTONEAREST);
        let mut info: MONITORINFO = std::mem::zeroed();
        info.cbSize = std::mem::size_of::<MONITORINFO>() as u32;
        if !monitor.is_null() && GetMonitorInfoW(monitor, &mut info) != 0 {
            let work = info.rcWork;
            let inside_w = (x + width).min(work.right) - x.max(work.left);
            let inside_h = (y + height).min(work.bottom) - y.max(work.top);
            if inside_w <= 0 || inside_h <= 0 {
                return false;
            }
            return (inside_w as i64) * (inside_h as i64) >= (width as i64) * (height as i64) * 6 / 10;
        }
    }
    false
}

fn parse_geometry(s: &str) -> Option<(i32, i32, i32, i32)> {
    let s = s.trim();
    let x_pos = s.find('x')?;
    let w: i32 = s[..x_pos].parse().ok()?;
    let rest = &s[x_pos + 1..];
    let sign_pos = rest.find(|c| c == '+' || c == '-')?;
    let h: i32 = rest[..sign_pos].parse().ok()?;
    let tail = &rest[sign_pos..];
    let second = tail[1..].find(|c| c == '+' || c == '-')? + 1;
    let sx: i32 = tail[..second].parse().ok()?;
    let sy: i32 = tail[second..].parse().ok()?;
    Some((w, h, sx, sy))
}

/// 窗口启动时的位置和大小：默认 1120×760（上限 92%×84%），在鼠标所在显示器居中、偏上 1/3。
/// 上次的位置如果还有一大半落在某台显示器里就沿用。
pub fn apply_geometry(window: &WebviewWindow, saved: &str) {
    let (vx, vy, vw, vh) = monitor_work_area();
    let sf = window.scale_factor().unwrap_or(1.0);
    let ww = vw as f64 / sf;
    let wh = vh as f64 / sf;
    let width_l = 1120.0_f64.min(ww * 0.92);
    let height_l = 760.0_f64.min(wh * 0.84);
    let mut w_phys = (width_l * sf).round() as i32;
    let mut h_phys = (height_l * sf).round() as i32;
    let mut x = vx + ((vw - w_phys) as f64 / 2.0).round() as i32;
    let mut y = vy + ((vh - h_phys) as f64 / 3.0).max(0.0).round() as i32;

    if let Some((sw, sh, sx, sy)) = parse_geometry(saved) {
        if sw >= 880 && sh >= 600 && rect_on_a_monitor(sx, sy, sw, sh) {
            w_phys = sw;
            h_phys = sh;
            x = sx;
            y = sy;
        }
    }
    let _ = window.set_size(PhysicalSize::new(w_phys.max(1) as u32, h_phys.max(1) as u32));
    let _ = window.set_position(PhysicalPosition::new(x, y));
}

/// 当前窗口的位置和大小，格式与旧版 tkinter 的 geometry 字符串一致："宽x高+X+Y"。
///
/// 尺寸用**内容区**（inner）大小：Tauri 的 `set_size` 设的就是内容区；
/// 位置用 `outer_position`（窗口外框左上角）：`set_position` 对应的也是它。
/// 两者配对保存 / 恢复，窗口大小才不会每启动一次就胀一圈。
pub fn geometry_string(window: &WebviewWindow) -> Option<String> {
    let size = window.inner_size().ok()?;
    let pos = window.outer_position().ok()?;
    let signed = |v: i32| {
        if v >= 0 {
            format!("+{v}")
        } else {
            format!("{v}")
        }
    };
    Some(format!(
        "{}x{}{}{}",
        size.width,
        size.height,
        signed(pos.x),
        signed(pos.y)
    ))
}

// ------------------------------------------------------------------ 文件相关

/// 文件是不是在 Windows / Program Files 这类系统目录里。
pub fn is_system_path(path: &str) -> bool {
    let norm = |p: &str| p.replace('/', "\\").to_lowercase();
    let abs = std::path::absolute(Path::new(path))
        .map(|p| p.to_string_lossy().into_owned())
        .unwrap_or_else(|_| path.to_string());
    let abs = norm(&abs);
    for name in ["SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"] {
        if let Ok(base) = std::env::var(name) {
            if base.is_empty() {
                continue;
            }
            let base = norm(&base);
            let base = base.trim_end_matches('\\');
            if abs.starts_with(&format!("{base}\\")) {
                return true;
            }
        }
    }
    false
}

/// 从注册表里取文件的类型名，取不到就用扩展名凑一个。
pub fn file_type_name(path: &str) -> String {
    static CACHE: OnceLock<Mutex<HashMap<String, String>>> = OnceLock::new();
    let cache = CACHE.get_or_init(|| Mutex::new(HashMap::new()));
    let ext = Path::new(path)
        .extension()
        .map(|e| format!(".{}", e.to_string_lossy().to_lowercase()))
        .unwrap_or_default();
    if let Some(hit) = cache.lock().unwrap().get(&ext) {
        return hit.clone();
    }
    let mut name = if ext.is_empty() {
        "文件".to_string()
    } else {
        format!("{} 文件", ext.trim_start_matches('.').to_uppercase())
    };
    if !ext.is_empty() {
        use winreg::enums::HKEY_CLASSES_ROOT;
        use winreg::RegKey;
        let hkcr = RegKey::predef(HKEY_CLASSES_ROOT);
        if let Ok(progid) = hkcr.open_subkey(&ext).and_then(|k| k.get_value::<String, _>("")) {
            if let Ok(desc) = hkcr
                .open_subkey(&progid)
                .and_then(|k| k.get_value::<String, _>(""))
            {
                if !desc.is_empty() {
                    name = desc;
                }
            }
        }
    }
    cache.lock().unwrap().insert(ext, name.clone());
    name
}

/// 用默认程序打开文件。
pub fn open_file(path: &str) -> Result<(), String> {
    use windows_sys::Win32::UI::Shell::ShellExecuteW;
    use windows_sys::Win32::UI::WindowsAndMessaging::SW_SHOWNORMAL;
    let verb: Vec<u16> = "open\0".encode_utf16().collect();
    let file: Vec<u16> = path.encode_utf16().chain(std::iter::once(0)).collect();
    let result = unsafe {
        ShellExecuteW(
            std::ptr::null_mut(),
            verb.as_ptr(),
            file.as_ptr(),
            std::ptr::null(),
            std::ptr::null(),
            SW_SHOWNORMAL,
        )
    };
    if result as isize > 32 {
        Ok(())
    } else {
        Err(format!(
            "无法打开这个文件：\n{}",
            std::io::Error::last_os_error()
        ))
    }
}

/// 在资源管理器中定位文件。
pub fn reveal_in_explorer(path: &str) -> Result<(), String> {
    if !Path::new(path).exists() {
        return Err(format!("文件已不存在：\n{path}"));
    }
    std::process::Command::new("explorer")
        .arg("/select,")
        .arg(Path::new(path))
        .spawn()
        .map(|_| ())
        .map_err(|e| format!("无法打开资源管理器：\n{e}"))
}

/// 把一段文字放进剪贴板（CF_UNICODETEXT）。
pub fn copy_to_clipboard(text: &str) -> Result<(), String> {
    use windows_sys::Win32::System::DataExchange::{CloseClipboard, EmptyClipboard, OpenClipboard, SetClipboardData};
    use windows_sys::Win32::System::Memory::{GlobalAlloc, GlobalLock, GlobalUnlock, GMEM_MOVEABLE};
    const CF_UNICODETEXT: u32 = 13;
    let wide: Vec<u16> = text.encode_utf16().chain(std::iter::once(0)).collect();
    unsafe {
        if OpenClipboard(std::ptr::null_mut()) == 0 {
            return Err("无法访问剪贴板".to_string());
        }
        let result = (|| -> Result<(), String> {
            EmptyClipboard();
            let bytes = wide.len() * std::mem::size_of::<u16>();
            let handle = GlobalAlloc(GMEM_MOVEABLE, bytes);
            if handle.is_null() {
                return Err("内存不足".to_string());
            }
            let ptr = GlobalLock(handle) as *mut u16;
            if ptr.is_null() {
                return Err("内存不足".to_string());
            }
            std::ptr::copy_nonoverlapping(wide.as_ptr(), ptr, wide.len());
            GlobalUnlock(handle);
            if SetClipboardData(CF_UNICODETEXT, handle).is_null() {
                return Err("无法写入剪贴板".to_string());
            }
            Ok(())
        })();
        CloseClipboard();
        result
    }
}
