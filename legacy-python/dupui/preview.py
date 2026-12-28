#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
文件缩略图
==========
直接向 Windows 资源管理器要缩略图（IShellItemImageFactory）：照片、视频能拿到画面，
别的文件类型拿到的是它在资源管理器里的图标。只用 ctypes，不依赖第三方库。

取缩略图可能要读盘、解码，所以放在后台线程里做，界面线程通过 queue.Queue 收结果。
"""

import ctypes
import os
import queue
import threading
from ctypes import wintypes

if __package__:
    from . import art
else:  # 以脚本方式直接运行时
    import art

_COINIT_APARTMENTTHREADED = 0x2
_SIIGBF_MEMORYONLY = 0x2            # 只用缓存里已有的，不去读盘


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]


_IID_ISHELLITEMIMAGEFACTORY = _GUID(0xBCC18B79, 0xBA16, 0x442F,
                                   (ctypes.c_ubyte * 8)(0x80, 0xC4, 0x8A, 0x59, 0xC3, 0x0C, 0x46, 0x3B))


class _SIZE(ctypes.Structure):
    _fields_ = [("cx", wintypes.LONG), ("cy", wintypes.LONG)]


class _BITMAP(ctypes.Structure):
    _fields_ = [("bmType", wintypes.LONG), ("bmWidth", wintypes.LONG), ("bmHeight", wintypes.LONG),
                ("bmWidthBytes", wintypes.LONG), ("bmPlanes", wintypes.WORD),
                ("bmBitsPixel", wintypes.WORD), ("bmBits", ctypes.c_void_p)]


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD),
                ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD),
                ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
                ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


_api = None


def _configure():
    """给用到的系统函数标好参数类型（64 位下指针不标类型会被截断）。只做一次。"""
    global _api
    if _api is None:
        shell = ctypes.OleDLL("shell32")       # OleDLL：按 HRESULT 自动检查返回值
        gdi32 = ctypes.WinDLL("gdi32")
        shell.SHCreateItemFromParsingName.argtypes = [
            wintypes.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p)]
        gdi32.GetObjectW.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p]
        gdi32.GetObjectW.restype = ctypes.c_int
        gdi32.DeleteObject.argtypes = [wintypes.HANDLE]
        _api = (shell, gdi32)
    return _api


def _bitmap_png(gdi32, hbm):
    """把一张 32 位 DIB 转成 PNG 字节（从左上角开始、RGBA、不预乘）。"""
    bm = _BITMAP()
    gdi32.GetObjectW(hbm, ctypes.sizeof(bm), ctypes.byref(bm))
    if bm.bmWidth <= 0 or bm.bmHeight <= 0 or bm.bmWidth * bm.bmHeight > 4096 * 4096:
        return None
    width, height = bm.bmWidth, abs(bm.bmHeight)
    if bm.bmBits and bm.bmBitsPixel == 32:
        buf = ctypes.string_at(bm.bmBits, bm.bmWidthBytes * height)
        stride = bm.bmWidthBytes
    else:
        return None                         # 系统给的缩略图都是 32 位 DIB，别的情况直接放弃

    compact = bytearray(width * height * 4)
    if stride == width * 4:
        compact[:] = buf
    else:
        for row in range(height):
            compact[row * width * 4:(row + 1) * width * 4] = buf[row * stride:row * stride + width * 4]

    out = bytearray(width * height * 4)
    if min(compact[3::4]) == 255:           # 绝大多数缩略图都不透明，直接换字节序就行
        out[0::4], out[1::4], out[2::4], out[3::4] = (
            compact[2::4], compact[1::4], compact[0::4], b"\xff" * (width * height))
    else:                                   # 图标一类带透明通道：先取消预乘
        for i in range(0, len(compact), 4):
            a = compact[i + 3]
            scale = 255.0 / a if a else 0.0
            out[i] = min(255, int(compact[i + 2] * scale + 0.5))
            out[i + 1] = min(255, int(compact[i + 1] * scale + 0.5))
            out[i + 2] = min(255, int(compact[i] * scale + 0.5))
            out[i + 3] = a
    return art.encode_png(width, height, bytes(out))


def shell_thumbnail(path, width, height, flags=0, memory_only=False):
    """取一个文件的缩略图，返回 (宽, 高, PNG 字节)；拿不到时返回 None。

    调用它的线程必须已经初始化过 COM（见 ThumbnailLoader）。
    flags=0 表示按请求的尺寸返回；memory_only=True 时只读缓存，不触发磁盘访问。
    """
    shell, gdi32 = _configure()
    factory = ctypes.c_void_p()
    try:
        # 这个接口只认绝对路径，相对路径会报「参数错误」
        shell.SHCreateItemFromParsingName(os.path.abspath(path), None,
                                          ctypes.byref(_IID_ISHELLITEMIMAGEFACTORY),
                                          ctypes.byref(factory))
    except OSError:
        return None
    try:
        vtable = ctypes.cast(factory, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        # IShellItemImageFactory: IUnknown 的 3 个方法之后就是 GetImage
        get_image = ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, _SIZE, wintypes.UINT,
                                       ctypes.POINTER(ctypes.c_void_p))(vtable[3])
        hbm = ctypes.c_void_p()
        if memory_only:
            flags |= _SIIGBF_MEMORYONLY
        hr = get_image(factory, _SIZE(width, height), flags, ctypes.byref(hbm))
        if hr != 0 or not hbm:
            return None
        try:
            return _bitmap_png(gdi32, hbm)
        finally:
            gdi32.DeleteObject(hbm)
    finally:
        ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p)(vtable[2])(factory)   # Release


class ThumbnailLoader:
    """后台线程里取缩略图。界面线程调用 request()，然后从 results 里取结果。

    results 里是 (序号, 路径, PNG 字节或 None)。序号用于丢弃过期的请求：
    用户快速上下移动选择时，只有最后一次请求的结果需要显示。
    """

    def __init__(self, width, height):
        self.size = (width, height)
        self.results = queue.Queue()
        self._requests = queue.Queue()
        self._seq = 0
        self._ready = threading.Event()
        self._ok = False
        self._thread = threading.Thread(target=self._run, daemon=True, name="thumbnails")
        self._thread.start()

    def request(self, path):
        """请求一个文件的缩略图，返回这次请求的序号。"""
        self._seq += 1
        self._requests.put((self._seq, path))
        return self._seq

    def close(self):
        """让后台线程退出，最多等它 2 秒（界面的 Tk 根窗口销毁之前调用）。"""
        self._requests.put(None)
        if self._thread.is_alive() and self._thread is not threading.current_thread():
            self._thread.join(2)

    @property
    def latest(self):
        return self._seq

    def wait_ready(self, timeout=2.0):
        """等后台线程启动完；返回这个系统上缩略图功能是否可用。"""
        self._ready.wait(timeout)
        return self._ok

    def _run(self):
        try:
            ctypes.oledll.ole32.CoInitializeEx(None, _COINIT_APARTMENTTHREADED)
        except OSError:
            self._ready.set()
            return
        try:
            self._ok = True
            self._ready.set()
            while True:
                item = self._requests.get()
                # 队列里还有更新的请求就不做过期的那个；遇到结束信号（None）就收工
                while self._requests.qsize():
                    item = self._requests.get_nowait()
                if item is None:
                    return
                seq, path = item
                try:
                    data = shell_thumbnail(path, *self.size)
                except Exception:
                    data = None
                self.results.put((seq, path, data))
        finally:
            ctypes.oledll.ole32.CoUninitialize()
