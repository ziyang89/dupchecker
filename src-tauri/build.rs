//! Tauri 构建脚本 + GNU 工具链下的 WebView2Loader 静态转发壳。
//!
//! 背景：webview2-com-sys 在 MSVC 下静态链接 WebView2LoaderStatic.lib，
//! 在 MinGW（x86_64-pc-windows-gnu）下却动态链接 WebView2Loader.dll，
//! 导致 exe 不是真正的单文件。这里在 GNU 工具链下用 gcc 编译
//! `shim/webview2_loader_shim.c`（内嵌 DLL 字节，运行时释放并转发调用），
//! 生成 `libWebView2Loader.dll.a` 放进 webview2-com-sys 的库搜索目录，
//! 让链接器优先选中它，从而不再依赖外部的 WebView2Loader.dll。

use std::env;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;

fn main() {
    tauri_build::build();

    println!("cargo:rerun-if-changed=shim/webview2_loader_shim.c");

    let target_env = env::var("CARGO_CFG_TARGET_ENV").unwrap_or_default();
    let target_os = env::var("CARGO_CFG_TARGET_OS").unwrap_or_default();
    if target_os != "windows" || target_env == "msvc" {
        return; // MSVC 工具链本来就静态链接，不用管
    }

    let out_dir = PathBuf::from(env::var("OUT_DIR").unwrap());
    let Some(x64_dir) = find_webview2_dir(&out_dir) else {
        println!("cargo:warning=没找到 webview2-com-sys 的 out/x64 目录，跳过 WebView2Loader 静态壳");
        return;
    };
    let dll_path = x64_dir.join("WebView2Loader.dll");
    let Ok(dll) = fs::read(&dll_path) else {
        println!("cargo:warning=读不到 {}，跳过 WebView2Loader 静态壳", dll_path.display());
        return;
    };
    println!("cargo:rerun-if-changed={}", dll_path.display());

    // 1) 生成 C 数组头文件（把 DLL 字节编进 exe）
    let mut inc = String::with_capacity(dll.len() * 6 + 128);
    inc.push_str("static const unsigned char kLoaderDll[] = {\n");
    for (i, b) in dll.iter().enumerate() {
        if i % 24 == 0 {
            inc.push_str("  ");
        }
        inc.push_str(&format!("{b},"));
        if i % 24 == 23 {
            inc.push('\n');
        }
    }
    inc.push_str("\n};\n");
    inc.push_str(&format!(
        "static const unsigned int kLoaderDllSize = {};\n",
        dll.len()
    ));
    let inc_path = out_dir.join("loader_dll.inc");
    fs::write(&inc_path, inc).expect("写 loader_dll.inc 失败");

    // 2) 用 gcc 编译壳、用 ar 打成静态库
    let shim_src = PathBuf::from(env::var("CARGO_MANIFEST_DIR").unwrap())
        .join("shim")
        .join("webview2_loader_shim.c");
    let obj = out_dir.join("webview2_loader_shim.o");
    let gcc = env::var("CC").unwrap_or_else(|_| "gcc".to_string());
    let status = Command::new(&gcc)
        .arg("-O2")
        .arg("-c")
        .arg(&shim_src)
        .arg("-o")
        .arg(&obj)
        .arg(format!("-I{}", out_dir.display()))
        .status();
    match status {
        Ok(s) if s.success() => {}
        other => {
            println!("cargo:warning=编译 WebView2Loader 静态壳失败（{other:?}），exe 将需要 WebView2Loader.dll");
            return;
        }
    }
    let ar = env::var("AR").unwrap_or_else(|_| "ar".to_string());
    let archive = x64_dir.join("libWebView2Loader.dll.a");
    let _ = fs::remove_file(&archive);
    let status = Command::new(&ar)
        .arg("rcs")
        .arg(&archive)
        .arg(&obj)
        .status();
    match status {
        Ok(s) if s.success() => {}
        other => {
            println!("cargo:warning=打包 WebView2Loader 静态壳失败（{other:?}），exe 将需要 WebView2Loader.dll");
        }
    }
}

/// 找到 webview2-com-sys 构建产物里的 out/x64 目录（不同 cargo 版本目录层级略有差别）。
fn find_webview2_dir(out_dir: &Path) -> Option<PathBuf> {
    // OUT_DIR 的层级随 cargo 版本不同（build/<pkg>-<hash>/out 或 build/<pkg>/<hash>/out），
    // 所以从 OUT_DIR 往上找，直到看见一个包含 build/webview2-com-sys 的目录（即 <profile> 目录）。
    let mut build_dir = None;
    for anc in out_dir.ancestors().take(6) {
        let candidate = anc.join("build").join("webview2-com-sys");
        if candidate.is_dir() {
            build_dir = Some(anc.join("build"));
            break;
        }
    }
    let build_dir = build_dir?;
    let entries = fs::read_dir(&build_dir).ok()?;
    for entry in entries.flatten() {
        let name = entry.file_name().to_string_lossy().into_owned();
        if !name.starts_with("webview2-com-sys") {
            continue;
        }
        let base = entry.path();
        // 目录层级有两种：<build>/webview2-com-sys/out/x64 与 <build>/webview2-com-sys/<hash>/out/x64
        let mut out_dirs = vec![base.join("out")];
        if let Ok(inner) = fs::read_dir(&base) {
            for sub in inner.flatten() {
                out_dirs.push(sub.path().join("out"));
            }
        }
        for out in out_dirs {
            for arch in ["x64", "x86_64"] {
                let c = out.join(arch);
                if c.join("WebView2Loader.dll").exists() {
                    return Some(c);
                }
            }
        }
    }
    None
}
