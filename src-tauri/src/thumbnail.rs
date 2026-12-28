//! 文件缩略图：直接向 Windows 资源管理器要缩略图（IShellItemImageFactory）。
//!
//! 照片、视频能拿到画面，别的文件类型拿到的是它在资源管理器里的图标。
//! 输出 PNG 的 data URL，前端直接塞进 <img>。调用方在自己的线程里调用即可
//! （函数内部会初始化 COM，结束后反初始化）。

use base64::Engine;
use windows::core::PCWSTR;
use windows::Win32::Foundation::SIZE;
use windows::Win32::Graphics::Gdi::{DeleteObject, GetObjectW, BITMAP, HBITMAP, HGDIOBJ};
use windows::Win32::System::Com::{CoInitializeEx, CoUninitialize, COINIT_APARTMENTTHREADED};
use windows::Win32::UI::Shell::{IShellItemImageFactory, SHCreateItemFromParsingName, SIIGBF};

/// 取一个文件的缩略图，返回 `data:image/png;base64,...`；拿不到时返回 None。
pub fn data_url(path: &str, width: u32, height: u32) -> Option<String> {
    let png = shell_thumbnail_png(path, width, height)?;
    Some(format!(
        "data:image/png;base64,{}",
        base64::engine::general_purpose::STANDARD.encode(png)
    ))
}

fn shell_thumbnail_png(path: &str, width: u32, height: u32) -> Option<Vec<u8>> {
    unsafe {
        let hr = CoInitializeEx(None, COINIT_APARTMENTTHREADED);
        let result = thumbnail_inner(path, width, height);
        if hr.is_ok() {
            CoUninitialize();
        }
        result
    }
}

unsafe fn thumbnail_inner(path: &str, width: u32, height: u32) -> Option<Vec<u8>> {
    // 这个接口只认绝对路径，相对路径会报「参数错误」
    let absolute = std::path::absolute(path).ok()?;
    let wide: Vec<u16> = absolute
        .to_string_lossy()
        .encode_utf16()
        .chain(std::iter::once(0))
        .collect();
    let factory: IShellItemImageFactory =
        SHCreateItemFromParsingName(PCWSTR(wide.as_ptr()), None).ok()?;
    let hbm: HBITMAP = factory
        .GetImage(
            SIZE {
                cx: width as i32,
                cy: height as i32,
            },
            SIIGBF(0),
        )
        .ok()?;
    let png = bitmap_to_png(hbm);
    let _ = DeleteObject(HGDIOBJ(hbm.0));
    png
}

/// 把一张 32 位 DIB 转成 PNG 字节（从左上角开始、RGBA、不预乘）。
unsafe fn bitmap_to_png(hbm: HBITMAP) -> Option<Vec<u8>> {
    let mut bm: BITMAP = std::mem::zeroed();
    if GetObjectW(
        HGDIOBJ(hbm.0),
        std::mem::size_of::<BITMAP>() as i32,
        Some(&mut bm as *mut BITMAP as *mut _),
    ) == 0
    {
        return None;
    }
    if bm.bmWidth <= 0 || bm.bmHeight <= 0 {
        return None;
    }
    if (bm.bmWidth as i64) * (bm.bmHeight as i64) > 4096 * 4096 {
        return None;
    }
    // 系统给的缩略图都是 32 位 DIB，别的情况直接放弃
    if bm.bmBits.is_null() || bm.bmBitsPixel != 32 {
        return None;
    }
    let width = bm.bmWidth as usize;
    let height = bm.bmHeight.unsigned_abs() as usize;
    let stride = bm.bmWidthBytes as usize;
    if stride < width * 4 {
        return None;
    }
    let buf = std::slice::from_raw_parts(bm.bmBits as *const u8, stride * height);

    let mut compact = vec![0u8; width * height * 4];
    if stride == width * 4 {
        compact.copy_from_slice(&buf[..width * height * 4]);
    } else {
        for row in 0..height {
            compact[row * width * 4..(row + 1) * width * 4]
                .copy_from_slice(&buf[row * stride..row * stride + width * 4]);
        }
    }

    let opaque = compact.chunks_exact(4).all(|p| p[3] == 255);
    let mut out = vec![0u8; width * height * 4];
    if opaque {
        // 绝大多数缩略图都不透明，直接换字节序就行
        for (i, px) in compact.chunks_exact(4).enumerate() {
            out[i * 4] = px[2];
            out[i * 4 + 1] = px[1];
            out[i * 4 + 2] = px[0];
            out[i * 4 + 3] = 255;
        }
    } else {
        // 图标一类带透明通道：先取消预乘
        for (i, px) in compact.chunks_exact(4).enumerate() {
            let a = px[3];
            let scale = if a > 0 { 255.0 / a as f64 } else { 0.0 };
            out[i * 4] = ((px[2] as f64 * scale) + 0.5).min(255.0) as u8;
            out[i * 4 + 1] = ((px[1] as f64 * scale) + 0.5).min(255.0) as u8;
            out[i * 4 + 2] = ((px[0] as f64 * scale) + 0.5).min(255.0) as u8;
            out[i * 4 + 3] = a;
        }
    }

    let mut png_bytes = Vec::new();
    {
        let mut encoder = png::Encoder::new(&mut png_bytes, width as u32, height as u32);
        encoder.set_color(png::ColorType::Rgba);
        encoder.set_depth(png::BitDepth::Eight);
        let mut writer = encoder.write_header().ok()?;
        writer.write_image_data(&out).ok()?;
    }
    Some(png_bytes)
}
