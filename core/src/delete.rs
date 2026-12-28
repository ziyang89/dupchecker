//! 删除（送回收站 / 永久删除）。
//!
//! 默认送 Windows 回收站（SHFileOperationW + FOF_ALLOWUNDO），整批一次调用，
//! 失败再逐个重试核对结果；永久删除则是 os.remove 的等价物，只读文件先去掉只读属性再试一次。

use serde::Serialize;
use std::fs;
use std::path::{Path, PathBuf};

/// 一个删除失败的文件。
#[derive(Debug, Clone, Serialize, PartialEq, Eq)]
pub struct FailedItem {
    pub path: String,
    pub reason: String,
}

/// 批量删除的结果。
#[derive(Debug, Clone, Serialize, Default, PartialEq, Eq)]
pub struct DeleteResult {
    pub deleted: Vec<String>,
    pub failed: Vec<FailedItem>,
    pub cancelled: bool,
}

/// 把一批路径交给资源管理器删除（进回收站）。返回 (返回码, 是否被用户中止)。
#[cfg(windows)]
fn recycle(paths: &[String], hwnd: Option<isize>) -> (i32, bool) {
    use std::os::windows::ffi::OsStrExt;
    use windows_sys::Win32::UI::Shell::{
        SHFileOperationW, SHFILEOPSTRUCTW, FOF_ALLOWUNDO, FOF_NOCONFIRMATION, FOF_NOERRORUI,
        FOF_SILENT, FOF_WANTNUKEWARNING, FO_DELETE,
    };

    // pFrom 需要「每个路径以 NUL 结尾，最后再补一个 NUL」
    let mut src: Vec<u16> = Vec::new();
    for p in paths {
        let abs = std::path::absolute(Path::new(p)).unwrap_or_else(|_| PathBuf::from(p));
        src.extend(abs.as_os_str().encode_wide());
        src.push(0);
    }
    src.push(0);

    let flags = FOF_ALLOWUNDO
        | FOF_NOCONFIRMATION
        | FOF_NOERRORUI
        | FOF_SILENT
        // 位置不支持回收站时弹系统确认框，而不是悄悄永久删除
        | FOF_WANTNUKEWARNING;

    let mut op: SHFILEOPSTRUCTW = unsafe { std::mem::zeroed() };
    op.hwnd = hwnd.map(|h| h as _).unwrap_or(std::ptr::null_mut());
    op.wFunc = FO_DELETE;
    op.pFrom = src.as_ptr();
    op.pTo = std::ptr::null();
    op.fFlags = flags as u16;
    let code = unsafe { SHFileOperationW(&mut op) };
    (code, op.fAnyOperationsAborted != 0)
}

#[cfg(not(windows))]
fn recycle(_paths: &[String], _hwnd: Option<isize>) -> (i32, bool) {
    (-1, false)
}

/// 送 Windows 回收站，成功返回 true。
pub fn recycle_one(path: &str, hwnd: Option<isize>) -> bool {
    let (code, aborted) = recycle(&[path.to_string()], hwnd);
    code == 0 && !aborted
}

/// 永久删除单个文件；成功返回 None，失败返回原因。
fn remove_forever(path: &str) -> Option<String> {
    match fs::remove_file(path) {
        Ok(()) => None,
        Err(e) if e.kind() == std::io::ErrorKind::PermissionDenied => {
            // 只读文件：去掉只读属性再试一次
            if let Ok(md) = fs::metadata(path) {
                let mut perms = md.permissions();
                if perms.readonly() {
                    #[allow(clippy::permissions_set_readonly_false)]
                    perms.set_readonly(false);
                    let _ = fs::set_permissions(path, perms);
                }
            }
            match fs::remove_file(path) {
                Ok(()) => None,
                Err(e2) => Some(e2.to_string()),
            }
        }
        Err(e) => Some(e.to_string()),
    }
}

enum One {
    Ok,
    Fail,
    Aborted,
}

/// 单个文件送回收站：Ok 成功，Fail 失败，Aborted 用户中止。
fn recycle_single(path: &str, hwnd: Option<isize>) -> One {
    let (code, aborted) = recycle(&[path.to_string()], hwnd);
    if code == 0 && !aborted {
        return One::Ok;
    }
    if aborted {
        return One::Aborted;
    }
    // 有些情况下返回码非 0 但文件其实已经删掉了
    if !Path::new(path).exists() {
        One::Ok
    } else {
        One::Fail
    }
}

/// 批量删除。`to_trash = true` 送回收站（可恢复），`false` 为永久删除。
///
/// `progress(done, total, path)` 每处理完一个文件回调一次。
/// `hwnd` 是调用方窗口句柄（传给系统删除确认框作父窗口），可传 None。
pub fn delete_files(
    paths: &[String],
    to_trash: bool,
    hwnd: Option<isize>,
    progress: &mut dyn FnMut(usize, usize, &str),
) -> DeleteResult {
    let mut result = DeleteResult::default();
    let total = paths.len();
    let mut done = 0usize;

    // 先摘掉已经不存在的，后面「文件不在了」才等于「删掉了」
    let mut todo: Vec<&str> = Vec::new();
    for p in paths {
        if Path::new(p).exists() {
            todo.push(p.as_str());
        } else {
            result.failed.push(FailedItem {
                path: p.clone(),
                reason: "文件已不存在".to_string(),
            });
            done += 1;
            progress(done, total, p);
        }
    }

    if !to_trash {
        for p in todo {
            match remove_forever(p) {
                None => {
                    result.deleted.push(p.to_string());
                }
                Some(reason) => {
                    result.failed.push(FailedItem {
                        path: p.to_string(),
                        reason,
                    });
                }
            }
            done += 1;
            progress(done, total, p);
        }
        return result;
    }

    let mut cancelled = false;
    for batch in todo.chunks(500) {
        if !cancelled {
            let batch_paths: Vec<String> = batch.iter().map(|s| s.to_string()).collect();
            let (code, aborted) = recycle(&batch_paths, hwnd);
            if code == 0 && !aborted {
                for p in batch {
                    result.deleted.push(p.to_string());
                    done += 1;
                    progress(done, total, p);
                }
                continue;
            }
            cancelled = aborted;
        }
        // 整批没成功（或者已被用户中止）：逐个核对结果
        for &p in batch {
            if !Path::new(p).exists() {
                result.deleted.push(p.to_string()); // 出错/中止之前就已经删掉的
            } else if cancelled {
                result.failed.push(FailedItem {
                    path: p.to_string(),
                    reason: "已取消".to_string(), // 不再重试，免得确认框弹个没完
                });
            } else {
                match recycle_single(p, hwnd) {
                    One::Ok => result.deleted.push(p.to_string()),
                    One::Aborted => {
                        cancelled = true;
                        result.failed.push(FailedItem {
                            path: p.to_string(),
                            reason: "已取消".to_string(),
                        });
                    }
                    One::Fail => {
                        if cancelled {
                            result.failed.push(FailedItem {
                                path: p.to_string(),
                                reason: "已取消".to_string(),
                            });
                        } else {
                            result.failed.push(FailedItem {
                                path: p.to_string(),
                                reason: "无法送入回收站（权限不足、文件被占用，或该位置不支持回收站）"
                                    .to_string(),
                            });
                        }
                    }
                }
            }
            done += 1;
            progress(done, total, p);
        }
    }
    result.cancelled = cancelled;
    result
}
