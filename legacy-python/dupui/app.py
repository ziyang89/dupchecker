#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
重复文件检查器的主窗口
====================
界面分三块：顶部的扫描设置、中间的结果区（空状态 / 扫描进度 / 结果列表 + 详情）、
底部的操作栏。扫描和删除都在后台线程里做，线程只往 queue.Queue 里发消息，
主线程定时取出来更新界面。

所有状态（扫描结果、勾选、设置）都放在 App 对象里而不放在控件上，
所以换主题时把整个窗口销毁重建就行，不会留下带着旧配色的控件。
"""

import ctypes
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import traceback
import tkinter as tk
from ctypes import wintypes
from tkinter import filedialog, messagebox, ttk

from dupcore import ScanCancelled, delete_files, human_size, scan_folder

if __package__:
    from . import preview
    from . import theme as th
    from . import widgets as w
else:  # 以脚本方式直接运行时
    import preview
    import theme as th
    import widgets as w

APP_TITLE = "重复文件检查器"

KEEP_POLICIES = (("oldest", "最早修改的"), ("newest", "最新修改的"),
                 ("short_name", "文件名最短的"), ("short_path", "路径最短的"))
MIN_SIZES = ((0, "不限"), (1024, "1 KB"), (100 * 1024, "100 KB"),
             (1024 * 1024, "1 MB"), (10 * 1024 * 1024, "10 MB"))
THEME_CHOICES = (("system", "跟随系统"), ("light", "浅色"), ("dark", "深色"))
FILTERS = (("all", "全部"), ("hash", "内容相同"), ("name", "名称相似"))

SCAN_BUTTONS = ("开始扫描", "停止扫描")
DELETE_BUTTONS = ("移入回收站 (999+)", "永久删除 (999+)")
FOLD_BUTTONS = ("全部折叠", "全部展开")
DETAIL_BUTTONS = ("隐藏详情", "显示详情")

DETAIL_WIDTH = 300         # 详情面板宽度（设计像素）
DETAIL_MIN_WINDOW = 1000   # 窗口窄于这个宽度时自动收起详情面板
CHECK_SIZE = 16            # 树里勾选框的宽度
ARROW_SIZE = 12            # 组标题行最前面那个展开箭头的宽度
GROUP_IMAGE = 32           # 组标题行的图：12px 箭头 + 4px 间隔 + 16px 勾选框
THUMB_SIZE = 200           # 详情面板里预览图的最大边长

DEFAULTS = {
    "folder": "", "recursive": True, "hash": True, "name": True, "threshold": 80,
    "min_size": 0, "skip_system": True, "keep": "oldest", "theme": "system",
    "detail": True, "advanced": False, "geometry": "",
}

REASON_TITLE = {"hash": "内容相同", "name": "名称相似"}
_file_types = {}           # 扩展名 -> 类型名（"JPEG 图像" 之类）


# ---------------------------------------------------------------- Win32 小工具
def resource_path(rel):
    """兼容 PyInstaller 单文件：运行时从临时目录取资源。"""
    if hasattr(sys, "_MEIPASS"):
        return os.path.join(sys._MEIPASS, rel)
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), rel)


def enable_dpi_awareness():
    """高分屏下避免界面模糊。"""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # Win8.1+
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()   # Win7
        except Exception:
            pass


def set_app_user_model_id():
    """让任务栏显示程序自身的图标，并且不和 python.exe 混在一组。"""
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            "DupChecker.Application.1")
    except Exception:
        pass


def window_handle(widget):
    """tk 窗口对应的 Win32 HWND（顶层窗口那个）。"""
    user32 = ctypes.windll.user32
    user32.GetParent.restype = ctypes.c_void_p
    return user32.GetParent(widget.winfo_id())


def enable_rounded_corners(root):
    """Win11 圆角窗口（DWMWCA_WINDOW_CORNER_PREFERENCE，老系统自动忽略）。"""
    try:
        pref = ctypes.c_int(2)      # DWMWCP_ROUND
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            ctypes.c_void_p(window_handle(root)), 33, ctypes.byref(pref), ctypes.sizeof(pref))
    except Exception:
        pass


class _RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("rcMonitor", _RECT), ("rcWork", _RECT),
                ("dwFlags", wintypes.DWORD)]


def monitor_work_area():
    """鼠标所在那台显示器的可用范围 (x, y, 宽, 高)，已经扣掉任务栏；取不到时退回主屏。

    不能按「所有显示器合起来的范围」居中：双屏时窗口会骑在两台屏幕中间。
    """
    user32 = ctypes.windll.user32
    try:
        point = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(point))
        user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
        user32.MonitorFromPoint.restype = wintypes.HMONITOR
        monitor = user32.MonitorFromPoint(point, 1)          # MONITOR_DEFAULTTOPRIMARY
        info = _MONITORINFO()
        info.cbSize = ctypes.sizeof(info)
        user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(_MONITORINFO)]
        if monitor and user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            work = info.rcWork
            return work.left, work.top, work.right - work.left, work.bottom - work.top
    except Exception:
        pass
    return 0, 0, user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)


def rect_on_a_monitor(x, y, width, height):
    """这块窗口区域是不是有一大半落在某台显示器里（上次的窗口位置还用不用得上）。"""
    try:
        user32 = ctypes.windll.user32
        rect = _RECT(x, y, x + width, y + height)
        user32.MonitorFromRect.argtypes = [ctypes.POINTER(_RECT), wintypes.DWORD]
        user32.MonitorFromRect.restype = wintypes.HMONITOR
        monitor = user32.MonitorFromRect(ctypes.byref(rect), 2)    # MONITOR_DEFAULTTONEAREST
        info = _MONITORINFO()
        info.cbSize = ctypes.sizeof(info)
        user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(_MONITORINFO)]
        if monitor and user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            work = info.rcWork
            inside_w = max(0, min(x + width, work.right) - max(x, work.left))
            inside_h = max(0, min(y + height, work.bottom) - max(y, work.top))
            return inside_w * inside_h >= width * height * 0.6
    except Exception:
        pass
    return False


def file_type_name(path):
    """从注册表里取文件的类型名，取不到就用扩展名凑一个。"""
    ext = os.path.splitext(path)[1].lower()
    if ext not in _file_types:
        name = (ext.lstrip(".").upper() + " 文件") if ext else "文件"
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, ext) as key:
                progid = winreg.QueryValueEx(key, "")[0]
            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, progid) as key:
                name = winreg.QueryValueEx(key, "")[0] or name
        except OSError:
            pass
        _file_types[ext] = name
    return _file_types[ext]


def is_system_path(path):
    """文件是不是在 Windows / Program Files 这类系统目录里。"""
    path = os.path.normcase(os.path.abspath(path))
    for name in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
        base = os.environ.get(name)
        if base and path.startswith(os.path.normcase(os.path.abspath(base)).rstrip("\\") + "\\"):
            return True
    return False


def open_file(path, parent):
    try:
        os.startfile(path)
    except OSError as e:
        messagebox.showerror(APP_TITLE, "无法打开这个文件：\n%s" % e, parent=parent)


def reveal_in_explorer(path, parent):
    """在资源管理器中定位文件。"""
    try:
        if os.path.exists(path):
            subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
        else:
            messagebox.showwarning(APP_TITLE, "文件已不存在：\n" + path, parent=parent)
    except Exception as e:
        messagebox.showerror(APP_TITLE, "无法打开资源管理器：\n%s" % e, parent=parent)


def fmt_elapsed(seconds):
    if seconds < 60:
        return "%.1f 秒" % seconds
    return "%d 分 %d 秒" % (seconds // 60, seconds % 60)


# --------------------------------------------------------------------- 设置
def settings_path():
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, "DupChecker", "settings.json")


def load_settings():
    """读回上次的设置；读不到或者类型不对的项一律用默认值。"""
    data = dict(DEFAULTS)
    try:
        with open(settings_path(), encoding="utf-8") as f:
            saved = json.load(f)
    except (OSError, ValueError):
        return data
    if not isinstance(saved, dict):
        return data
    for key, default in DEFAULTS.items():
        value = saved.get(key)
        same_kind = (isinstance(value, bool) if isinstance(default, bool)
                     else type(value) is type(default))
        if same_kind:
            data[key] = value
    data["threshold"] = min(95, max(50, data["threshold"]))
    if data["min_size"] not in dict((value, value) for value, _t in MIN_SIZES):
        data["min_size"] = 0
    if data["keep"] not in dict(KEEP_POLICIES):
        data["keep"] = "oldest"
    if data["theme"] not in dict(THEME_CHOICES):
        data["theme"] = "system"
    return data


def save_settings(settings):
    try:
        path = settings_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(settings, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except OSError:
        pass        # 设置存不下不算错误，下次用默认值就是了


class App:
    """主窗口。"""

    def __init__(self):
        enable_dpi_awareness()
        self.settings = load_settings()
        self.msg_queue = queue.Queue()
        self.cancel_flag = threading.Event()
        self.scan_thread = None
        self.task = None          # None / "scan" / "delete"：后台正在做什么
        self.groups = []          # dupcore 返回的分组
        self.checked = set()      # 勾选了要删除的路径
        self.open_state = {}      # id(组) -> 是否展开
        self.filter_kind = "all"
        self.search = ""
        self.stats = {}
        self.selected_path = None
        self.notice = None        # 结果区显示的那条提示 (角色, 标题, 正文行)
        self._thumbs = {}         # 路径 -> 预览图（None 表示取不到）
        self._thumb_path = None
        self._thumb_seq = 0
        self._last_keep_policy = self.settings["keep"]
        self._status_job = None
        self._status_text = ""
        self._search_job = None
        self._layout_job = None
        self._detail_job = None
        self._scan_folder = ""
        self._hash_stage = None
        self._create_window()

    @property
    def busy(self):
        return self.task is not None

    def run(self):
        self.root.mainloop()

    # ------------------------------------------------------------- 建窗口
    def _palette(self):
        name = self.settings["theme"]
        if name == "system":
            name = "dark" if th.system_prefers_dark() else "light"
        return th.PALETTES[name]

    def _create_window(self):
        self.root = tk.Tk()
        self.root.withdraw()            # 布局好了再显示，免得闪一下
        self.root.title(APP_TITLE)
        self.root.option_add("*tearOff", False)
        self.root.report_callback_exception = self._on_callback_error
        set_app_user_model_id()
        try:
            scale = max(1.0, self.root.winfo_fpixels("1i") / 96.0)
        except tk.TclError:
            scale = 1.0
        self.theme = th.Theme(self.root, self._palette(), scale)
        self.t, self.p, self.px = self.theme, self.theme.p, self.theme.px
        self.loader = preview.ThumbnailLoader(self.px(THUMB_SIZE), self.px(THUMB_SIZE))
        self._thumbs = {}
        # after 的定时器编号在每个新窗口里都从头数，旧编号留着可能会取消错对象
        self._status_job = self._search_job = self._layout_job = self._detail_job = None
        self.pane_kind = "idle"
        self.detail_shown = False
        self.content_y = self.px(92)
        self.size_of = {}        # 路径 -> 大小
        self.item_path = {}      # 文件行的 iid -> 文件记录
        self.item_group = {}     # 行的 iid -> 所在组的下标
        self.group_item = {}     # 组下标 -> 组标题行的 iid
        self.group_ids = set()   # 所有组标题行的 iid
        self.rows = {}           # 组下标 -> [(iid, 文件记录), ...]
        self.thumb_area = None
        self._thumb_item = None
        self._detail_height = 0
        self._build_vars()
        self._build_ui()
        self._set_window_icon()
        th.set_dark_titlebar(self.root, self.p.dark)
        enable_rounded_corners(self.root)
        self._apply_geometry()
        self._restore_pane()
        self.root.deiconify()
        self.path_field.entry.focus_set()
        self.root.after(50, self._pump)
        self.root.after(2000, self._watch_system_theme)

    def _retheme(self):
        """换主题：ttk 的样式是全局的，干脆把整个窗口重建一遍。"""
        self._remember_geometry()
        save_settings(self.settings)
        self._close_window()
        self._create_window()

    def _close_window(self):
        """销毁窗口之前要做的事：停掉定时器和缩略图线程。"""
        try:
            # destroy() 不会取消挂起的 after 回调，它们之后还会触发并报错，所以要自己收干净
            for job in self.root.tk.splitlist(self.root.tk.call("after", "info")):
                self.root.after_cancel(job)
            self.loader.close()
            self.root.destroy()
        except tk.TclError:
            pass

    def _restore_pane(self):
        """重建窗口后把结果区恢复到原来的状态。"""
        if self.task == "scan":
            self._set_pane("scan", self._pane_scan)
        elif self.groups:
            self._set_pane("results", self._pane_results)
        elif self.notice:
            self._set_pane("notice", lambda: self._pane_notice(*self.notice))
        else:
            self._set_pane("idle", self._pane_idle)
        self._set_busy(self.task)      # 后台任务还在跑的话，新窗口里的控件要照旧禁用
        self._status(self._status_text)

    def _apply_geometry(self):
        px, root = self.px, self.root
        vx, vy, vw, vh = monitor_work_area()
        width, height = min(px(1120), int(vw * 0.92)), min(px(760), int(vh * 0.84))
        x, y = vx + (vw - width) // 2, vy + max(0, (vh - height) // 3)
        # 沿用上次的窗口位置：得有一大半还落在某台显示器里（副屏在左边时坐标是负的）
        saved = re.match(r"^(\d+)x(\d+)([+-]\d+)([+-]\d+)$", self.settings["geometry"])
        if saved:
            w, h, sx, sy = (int(v) for v in saved.groups())
            if w >= px(880) and h >= px(600) and rect_on_a_monitor(sx, sy, w, h):
                width, height, x, y = w, h, sx, sy
        root.minsize(px(880), px(600))
        root.geometry("%dx%d+%d+%d" % (width, height, x, y))

    def _remember_geometry(self):
        try:
            if self.root.state() == "normal":
                self.settings["geometry"] = self.root.geometry()
        except tk.TclError:
            pass

    def _set_window_icon(self):
        """按容器尺寸加载多尺寸 ICO，标题栏和任务栏图标在任意 DPI 下都不拉伸。"""
        try:
            ico = resource_path("appicon.ico")
            if not os.path.exists(ico):
                return
            # 先用 Tk 自己的办法把图标设上作为兜底，再按标题栏和任务栏各自的尺寸重新加载一遍。
            # 顺序不能反：iconbitmap 会把大小两个图标设成同一个句柄，标题栏的小图标是被缩小的大图标。
            self.root.iconbitmap(ico)
            user32 = ctypes.windll.user32
            # WM_SETICON 要发给顶层窗口；winfo_id() 拿到的是它里面那个子窗口
            hwnd = window_handle(self.root)
            setter = getattr(user32, "SetClassLongPtrW", None)    # 32 位系统上只有 SetClassLongW
            if setter is not None:
                setter.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
                setter.restype = ctypes.c_void_p
            user32.LoadImageW.argtypes = [
                ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint,
                ctypes.c_int, ctypes.c_int, ctypes.c_uint]
            user32.LoadImageW.restype = ctypes.c_void_p
            user32.SendMessageW.argtypes = [
                ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
            user32.SendMessageW.restype = ctypes.c_void_p
            cx_small, cy_small = user32.GetSystemMetrics(49), user32.GetSystemMetrics(50)
            cx_big, cy_big = user32.GetSystemMetrics(11), user32.GetSystemMetrics(12)
            IMAGE_ICON, LR_LOADFROMFILE = 1, 0x10
            big = user32.LoadImageW(None, ico, IMAGE_ICON, cx_big, cy_big, LR_LOADFROMFILE)
            small = user32.LoadImageW(None, ico, IMAGE_ICON, cx_small, cy_small, LR_LOADFROMFILE)
            # WM_SETICON：ICON_BIG=1（任务栏/Alt+Tab），ICON_SMALL=0（标题栏）
            if big:
                user32.SendMessageW(hwnd, 0x80, ctypes.c_void_p(1), big)
                if setter is not None:
                    setter(hwnd, -14, big)        # GCLP_HICON
            if small:
                user32.SendMessageW(hwnd, 0x80, ctypes.c_void_p(0), small)
                if setter is not None:
                    setter(hwnd, -34, small)      # GCLP_HICONSM
        except Exception:
            pass

    def _on_callback_error(self, exc_type, exc_value, exc_tb):
        """界面回调里没接住的异常：记日志并告诉用户，而不是让按钮悄悄失灵。"""
        try:
            os.makedirs(os.path.dirname(settings_path()), exist_ok=True)
            with open(os.path.join(os.path.dirname(settings_path()), "error.log"),
                      "a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S\n")
                        + "".join(traceback.format_exception(exc_type, exc_value, exc_tb)) + "\n")
        except OSError:
            pass
        messagebox.showerror(APP_TITLE, "程序遇到了一个错误：\n\n%s\n\n详情已写入 error.log。"
                            % exc_value, parent=self.root)

    # --------------------------------------------------------------- 变量
    def _build_vars(self):
        s, root = self.settings, self.root
        self.var_folder = tk.StringVar(root, s["folder"])
        self.var_recursive = tk.BooleanVar(root, s["recursive"])
        self.var_hash = tk.BooleanVar(root, s["hash"])
        self.var_name = tk.BooleanVar(root, s["name"])
        self.var_skip_system = tk.BooleanVar(root, s["skip_system"])
        self.var_permanent = tk.BooleanVar(root, False)      # 永久删除每次启动都回到关闭
        self.var_search = tk.StringVar(root)
        self.var_search.trace_add("write", self._on_search_changed)
        self.var_permanent.trace_add("write", lambda *_: self._sync_actions())
        # 控件一变就记进设置里。路径是逐字输入的，只在关闭或扫描时存盘；
        # 开关和相似度一拨动就存盘，这样没扫描就退出也不会丢
        self.var_folder.trace_add("write", self._remember_options)
        for var in (self.var_recursive, self.var_hash, self.var_name, self.var_skip_system):
            var.trace_add("write", lambda *_: (self._remember_options(), save_settings(self.settings)))

    def _remember_options(self, *_args):
        self.settings.update(folder=self.var_folder.get(), recursive=self.var_recursive.get(),
                             hash=self.var_hash.get(), name=self.var_name.get(),
                             skip_system=self.var_skip_system.get())

    # --------------------------------------------------------------- 界面
    def _build_ui(self):
        p, px = self.p, self.px
        self.root.configure(bg=p.bg)
        body = tk.Frame(self.root, bg=p.bg)
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=1)
        body.rowconfigure(1, weight=1)

        self._build_toolbar(body)

        self.center = tk.Frame(body, bg=p.bg)
        self.center.grid(row=1, column=0, sticky="nsew")

        self._build_actions(body)

        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.root.bind("<F5>", lambda _e: self.on_scan())
        self.root.bind("<Escape>", lambda _e: self._cancel_scan())
        self.root.bind("<Configure>", self._on_root_resize, add="+")

    def _build_toolbar(self, body):
        t, p, px = self.t, self.p, self.px
        card = w.Card(body, t)
        card.grid(row=0, column=0, sticky="ew", padx=px(16), pady=(px(14), 0))
        inner = tk.Frame(card, bg=p.card)
        inner.pack(fill="x", padx=px(14), pady=px(12))

        row = tk.Frame(inner, bg=p.card)
        row.pack(fill="x")
        self.path_field = w.RoundField(row, t, self.var_folder, icon=t.image("folder"),
                                       placeholder="输入或选择要检查的文件夹")
        self.path_field.pack(side="left", fill="x", expand=True)
        self.btn_browse = t.button(row, "浏览…", command=self.on_browse)
        self.btn_browse.pack(side="left", padx=(px(8), 0))
        self.btn_scan = t.button(row, "开始扫描", "accent", command=self.on_scan, texts=SCAN_BUTTONS)
        self.btn_scan.pack(side="left", padx=(px(8), 0))
        self.path_field.entry.bind("<Return>", lambda _e: self.on_scan())

        row = tk.Frame(inner, bg=p.card)
        row.pack(fill="x", pady=(px(12), 0))
        self.sw_recursive = t.switch(row, "包含子文件夹", self.var_recursive)
        self.sw_recursive.pack(side="left")
        self.sw_hash = t.switch(row, "内容相同", self.var_hash)
        self.sw_hash.pack(side="left", padx=(px(22), 0))
        self.sw_name = t.switch(row, "文件名相似", self.var_name, command=self._sync_options)
        self.sw_name.pack(side="left", padx=(px(22), 0))
        ttk.Label(row, text="相似度", style="CardMuted.TLabel").pack(side="left", padx=(px(22), 0))
        self.slider = w.Slider(row, t, px(130), command=self._on_slide)
        self.slider.pack(side="left", padx=(px(8), 0))
        self.slider.set((self.settings["threshold"] - 50) / 45.0)
        self.lbl_threshold = ttk.Label(row, text="%d%%" % self.settings["threshold"],
                                       style="Card.TLabel", width=4)
        self.lbl_threshold.pack(side="left")
        self.btn_more = t.button(row, "高级选项 ▾", "subtle", small=True,
                                 texts=("高级选项 ▾", "收起选项 ▾"), command=self._toggle_advanced)
        self.btn_more.pack(side="right")

        # 高级选项：平时收起
        self.menus = {}
        self.advanced = tk.Frame(inner, bg=p.card)
        self.menu_min = self._menu_button(self.advanced, "忽略小于", MIN_SIZES, "min_size",
                                          hint="下次扫描时生效")
        self.menu_min.pack(side="left")
        self.menu_keep = self._menu_button(self.advanced, "保留", KEEP_POLICIES, "keep",
                                           on_pick=lambda _v: self._on_keep_policy())
        self.menu_keep.pack(side="left", padx=(px(12), 0))
        self.sw_system = t.switch(self.advanced, "跳过隐藏和系统文件", self.var_skip_system)
        self.sw_system.pack(side="left", padx=(px(12), 0))
        # 等菜单自己收起来再重建窗口
        self.menu_theme = self._menu_button(self.advanced, "主题", THEME_CHOICES, "theme",
                                            on_pick=lambda _v: self.root.after(50, self._retheme))
        self.menu_theme.pack(side="right")
        if self.settings["advanced"]:
            self.advanced.pack(fill="x", pady=(px(12), 0))
        self._sync_options()

    def _menu_button(self, master, label, options, key, on_pick=None, hint=None):
        """「保留：最早修改的 ▾」这样的下拉按钮。options 是 [(值, 显示文字), ...]。"""
        t, setting = self.t, self.settings
        names = dict(options)
        prefix = label + "："
        var = tk.StringVar(self.root, prefix + names[setting[key]])
        current = tk.StringVar(self.root, setting[key])     # 让菜单在当前选项前显示圆点
        btn = t.button(master, "", small=True, texts=[prefix + text for text in names.values()])
        menu = t.menu(btn)

        def pick(value):
            def chosen():
                if setting[key] == value:
                    return
                setting[key] = value
                save_settings(setting)
                var.set(prefix + names[value])
                if hint:
                    self._status(hint, transient=True)
                if on_pick:
                    on_pick(value)
            return chosen

        for value, text in options:
            menu.add_radiobutton(label=text, value=value, variable=current, command=pick(value))
        self.menus[key] = menu
        btn.configure(textvariable=var, command=lambda: self._popup(menu, btn))
        return btn

    @staticmethod
    def _popup(menu, widget):
        try:
            menu.tk_popup(widget.winfo_rootx(), widget.winfo_rooty() + widget.winfo_height())
        finally:
            menu.grab_release()

    def _toggle_advanced(self):
        show = not self.settings["advanced"]
        self.settings["advanced"] = show
        save_settings(self.settings)
        self.settings["advanced"] = show
        if show:
            self.advanced.pack(fill="x", pady=(self.px(12), 0))
        else:
            self.advanced.pack_forget()
        self.btn_more.configure(text="收起选项 ▾" if show else "高级选项 ▾")

    def _on_slide(self, fraction):
        self.settings["threshold"] = 50 + round(fraction * 45)
        self.lbl_threshold.configure(text="%d%%" % self.settings["threshold"])
        save_settings(self.settings)

    def _sync_options(self):
        """关掉「文件名相似」或者正在扫描时，相似度滑块跟着失效。"""
        on = self.var_name.get() and not self.busy
        self.slider.configure(state="normal" if on else "disabled")
        self.lbl_threshold.configure(foreground=self.p.text if on else self.p.text3)

    def _build_actions(self, body):
        t, p, px = self.t, self.p, self.px
        bar = tk.Frame(body, bg=p.bg)
        bar.grid(row=2, column=0, sticky="ew", padx=px(16), pady=(px(12), px(12)))

        right = tk.Frame(bar, bg=p.bg)
        right.pack(side="right")
        self.sw_perm = t.switch(right, "永久删除", self.var_permanent, on="bg", tone="danger")
        self.sw_perm.pack(side="left", padx=(0, px(16)))
        self.btn_delete = t.button(right, "移入回收站", "accent", command=self.on_delete,
                                   texts=DELETE_BUTTONS, on="bg")
        self.btn_delete.pack(side="left")

        middle = tk.Frame(bar, bg=p.bg)
        middle.pack(side="right", padx=(0, px(20)))
        self.btn_suggest = t.button(middle, "按建议勾选", on="bg", small=True,
                                    command=self.select_suggested)
        self.btn_suggest.pack(side="left", padx=(0, px(6)))
        self.btn_invert = t.button(middle, "反选", on="bg", small=True, command=self.invert_selection)
        self.btn_invert.pack(side="left", padx=(0, px(6)))
        self.btn_clear = t.button(middle, "清空勾选", on="bg", small=True, command=self.clear_selection)
        self.btn_clear.pack(side="left")

        left = tk.Frame(bar, bg=p.bg)
        left.pack(side="left", fill="x", expand=True)
        self.lbl_summary = ttk.Label(left, text="", style="TLabel")
        self.lbl_summary.pack(anchor="w")
        self.lbl_status = ttk.Label(left, text="", style="Muted.TLabel")
        self.lbl_status.pack(anchor="w")

    def _sync_actions(self):
        """底部操作栏：勾选汇总，以及删除按钮的文字、颜色、可用状态。"""
        if not hasattr(self, "btn_delete") or not self.btn_delete.winfo_exists():
            return
        count = len(self.checked)
        if count:
            size = sum(self.size_of.get(path, 0) for path in self.checked)
            self.lbl_summary.configure(text="已勾选 %d 个文件，可释放约 %s" % (count, human_size(size)),
                                       style="TLabel")
        else:
            self.lbl_summary.configure(text="还没有勾选任何文件", style="Muted.TLabel")
        permanent = self.var_permanent.get()
        verb = "永久删除" if permanent else "移入回收站"
        text = verb if not count else "%s (%s)" % (verb, count if count < 1000 else "999+")
        self.btn_delete.configure(
            text=text,
            style=self.t.button_style("danger" if permanent else "accent", DELETE_BUTTONS, on="bg"))
        can_edit = bool(self.groups) and not self.busy
        for widget in (self.btn_suggest, self.btn_invert, self.btn_clear):
            widget.state(["!disabled" if can_edit else "disabled"])
        self.btn_delete.state(["!disabled" if can_edit and count else "disabled"])

    def _status(self, text, transient=False):
        """底部状态栏。transient=True 的消息几秒后换回原来的内容。"""
        if self._status_job:
            self.root.after_cancel(self._status_job)
            self._status_job = None
        if not transient:
            self._status_text = text
        elif text != self._status_text:
            self._status_job = self.root.after(4000, self._restore_status)
        self.lbl_status.configure(text=text)

    def _restore_status(self):
        self._status_job = None
        self.lbl_status.configure(text=self._status_text)

    # ----------------------------------------------------------- 中间区域
    def _set_pane(self, kind, builder):
        for child in self.center.winfo_children():
            child.destroy()
        self.pane_kind = kind
        builder()

    def _pane_idle(self):
        """还没扫描：引导用户选文件夹。"""
        t, p, px = self.t, self.p, self.px
        pane = tk.Frame(self.center, bg=p.bg)
        pane.pack(fill="both", expand=True)
        box = tk.Frame(pane, bg=p.bg)
        box.place(relx=0.5, rely=0.44, anchor="center")
        logo = tk.PhotoImage(file=resource_path("appicon_master.png"), master=self.root)
        factor = max(1, round(logo.width() / px(112)))
        if factor > 1:
            logo = logo.subsample(factor, factor)
        self._logo = logo
        tk.Label(box, image=logo, bg=p.bg).pack()
        ttk.Label(box, text="选择一个文件夹，开始查找重复文件", style="Stat.TLabel").pack(
            pady=(px(22), px(8)))
        ttk.Label(box, text="逐字节比对文件内容，或按文件名相似度找出可能的副本。\n"
                            "确认之后才会删除，默认移入回收站。",
                  style="Muted.TLabel", justify="center").pack()
        t.button(box, "选择文件夹", "accent", command=self.on_browse, on="bg").pack(pady=(px(20), 0))

    def _pane_scan(self):
        """扫描中：阶段、进度和当前文件。"""
        t, p, px = self.t, self.p, self.px
        pane = tk.Frame(self.center, bg=p.bg)
        pane.pack(fill="both", expand=True)
        card = w.Card(pane, t, width=px(460), height=px(206))
        card.place(relx=0.5, rely=0.42, anchor="center")
        inner = tk.Frame(card, bg=p.card)
        inner.place(x=px(28), y=px(26), relwidth=1.0, width=-2 * px(28),
                    relheight=1.0, height=-2 * px(26))
        self.scan_title = ttk.Label(inner, text="准备中", style="CardTitle.TLabel")
        self.scan_title.pack(anchor="w")
        self.scan_bar = w.Progress(inner, t, px(404))
        self.scan_bar.pack(fill="x", pady=(px(16), px(10)))
        self.scan_line1 = ttk.Label(inner, text="", style="Card.TLabel")
        self.scan_line1.pack(anchor="w")
        self.scan_line2 = ttk.Label(inner, text="", style="CardFaint.TLabel")
        self.scan_line2.pack(anchor="w", pady=(px(2), 0))
        self.btn_cancel_scan = t.button(inner, "取消扫描", small=True, command=self._cancel_scan)
        self.btn_cancel_scan.pack(anchor="w", pady=(px(18), 0))

    def _pane_notice(self, role, title, lines):
        """「没有发现重复」「扫描出错」这类只有一段文字的页面。role 决定图标颜色。"""
        t, p, px = self.t, self.p, self.px
        self.notice = (role, title, lines)
        pane = tk.Frame(self.center, bg=p.bg)
        pane.pack(fill="both", expand=True)
        box = tk.Frame(pane, bg=p.bg)
        box.place(relx=0.5, rely=0.42, anchor="center")
        glyph, color = {"ok": ("\ue73e", p.ok), "danger": ("\ue783", p.danger_text),
                        "muted": ("\ue946", p.text2)}[role]
        tk.Label(box, text=glyph, font=(t.icon_font, -px(44)), fg=color, bg=p.bg).pack()
        ttk.Label(box, text=title, style="Stat.TLabel").pack(pady=(px(12), px(6)))
        for index, line in enumerate(lines):
            ttk.Label(box, text=line, style="Muted.TLabel" if index == 0 else "Faint.TLabel").pack()
        t.button(box, "重新扫描", on="bg", command=self.on_scan).pack(pady=(px(20), 0))

    def _pane_results(self):
        t, p, px = self.t, self.p, self.px
        pane = tk.Frame(self.center, bg=p.bg)
        pane.pack(fill="both", expand=True)
        card = w.Card(pane, t, width=px(100), height=px(100))
        card.pack(fill="both", expand=True, padx=px(16), pady=px(14))
        self.res_card = card
        card.bind("<Configure>", self._on_card_resize, add="+")

        pad = px(18)
        head = tk.Frame(card, bg=p.card)
        head.place(x=pad, y=px(12), relwidth=1.0, width=-2 * pad, height=px(28))
        self.stat_labels = []
        for style in ("CardMuted.TLabel", "CardTitle.TLabel", "CardMuted.TLabel", "CardTitle.TLabel"):
            label = ttk.Label(head, style=style)
            label.pack(side="left")
            self.stat_labels.append(label)
        self.btn_detail = t.button(head, DETAIL_BUTTONS[0], "subtle", small=True,
                                   texts=DETAIL_BUTTONS, command=self._toggle_detail)
        self.btn_detail.pack(side="right")

        tools = tk.Frame(card, bg=p.card)
        tools.place(x=pad, y=px(52), relwidth=1.0, width=-2 * pad, height=px(26))
        filter_texts = ["%s (999+)" % title for _kind, title in FILTERS]
        self.filter_buttons = []
        for kind, title in FILTERS:
            btn = t.button(tools, title, "subtle", small=True, texts=filter_texts,
                           command=lambda k=kind: self._set_filter(k))
            btn.pack(side="left", padx=(0, px(6)))
            self.filter_buttons.append((kind, btn))
        self.search_field = w.RoundField(tools, t, self.var_search, icon=t.image("magnifier"),
                                         placeholder="搜索文件名或路径", width=px(220))
        self.search_field.configure(height=px(26))
        self.search_field.pack(side="right", padx=(px(10), 0))
        self.btn_fold = t.button(tools, FOLD_BUTTONS[0], "subtle", small=True,
                                 texts=FOLD_BUTTONS, command=self._expand_all)
        self.btn_fold.pack(side="right")

        tree = ttk.Treeview(card, columns=("size", "mtime", "folder"), show="tree headings",
                            selectmode="extended", style="Treeview")
        self.tree = tree
        tree.place(x=0, y=self.content_y, relwidth=1.0, width=0,
                   relheight=1.0, height=-(self.content_y + px(8)))
        self.vsb = vsb = w.ThinBar(card, t, command=tree.yview)
        tree.configure(yscrollcommand=vsb.set)      # 列表 / 滚动条 / 详情怎么摆见 _layout_list
        t.configure_tree_tags(tree)
        tree.heading("#0", text="名称", anchor="w")
        tree.heading("size", text="大小", anchor="w")
        tree.heading("mtime", text="修改时间", anchor="w")
        tree.heading("folder", text="位置", anchor="w")
        tree.column("#0", width=px(340), minwidth=px(180), stretch=True)
        tree.column("size", width=px(96), minwidth=px(84), stretch=False, anchor="e")
        tree.column("mtime", width=px(132), minwidth=px(132), stretch=False)
        tree.column("folder", width=px(260), minwidth=px(120), stretch=True)

        self.detail = tk.Frame(card, bg=p.card)
        self.no_match = tk.Label(card, text="没有匹配的文件", bg=p.card, fg=p.text2, font=t.font(13))
        self._bind_tree()
        self._render_header()
        self._render_tree()
        self._layout_results()

    def _toggle_detail(self):
        self.settings["detail"] = not self.settings["detail"]
        save_settings(self.settings)
        self._layout_results()

    def _on_card_resize(self, _event):
        if self._layout_job:
            self.root.after_cancel(self._layout_job)
        self._layout_job = self.root.after_idle(self._layout_results)

    def _on_root_resize(self, event):
        if str(event.widget) == str(self.root) and self.pane_kind == "results":
            self._on_card_resize(event)

    def _layout_results(self):
        """按窗口宽度和设置决定详情面板显不显示，然后画分隔线。"""
        self._layout_job = None
        card = getattr(self, "res_card", None)
        if card is None or not card.winfo_exists() or self.pane_kind != "results":
            return
        px, p = self.px, self.p
        too_narrow = self.root.winfo_width() < px(DETAIL_MIN_WINDOW)
        show = self.settings["detail"] and not too_narrow
        was_shown = self.detail_shown
        if show:
            self.detail.place(relx=1.0, x=-px(DETAIL_WIDTH), y=self.content_y, width=px(DETAIL_WIDTH),
                              relheight=1.0, height=-(self.content_y + px(8)))
        else:
            self.detail.place_forget()
        self.detail_shown = show
        self._layout_list()
        # 窗口太窄时放不下详情面板：按钮禁用，免得点下去把「显示详情」的设置关掉
        self.btn_detail.configure(text=DETAIL_BUTTONS[0] if show else DETAIL_BUTTONS[1],
                                  state="disabled" if too_narrow else "!disabled")
        if show and (not was_shown or abs(self.detail.winfo_height() - self._detail_height) >= px(16)):
            self._refresh_detail()           # 预览区的高度要跟着面板高度变

        width, height = card.winfo_width(), card.winfo_height()
        card.delete("line")
        card.create_line(px(18), self.content_y - px(10), width - px(18), self.content_y - px(10),
                         fill=p.divider, tags="line")
        if show:
            split = width - px(DETAIL_WIDTH) - 1
            card.create_line(split, self.content_y, split, height - px(8), fill=p.divider, tags="line")

    def _layout_list(self):
        """列表、滚动条、详情面板各占多宽。

        有行的时候滚动条占一条固定的窄边，不压在列表上；
        显示详情时，列表和详情之间留 1 像素给分隔线。
        """
        px, show = self.px, self.detail_shown
        edge = px(DETAIL_WIDTH) + 1 if show else 0
        gutter = px(12) if self.rows else 0
        self.tree.place_configure(width=-(edge + gutter))
        if self.rows:
            self.vsb.place(relx=1.0, x=-edge, y=self.content_y, anchor="ne", width=px(12),
                           relheight=1.0, height=-(self.content_y + px(8)))
        else:
            self.vsb.place_forget()

    # ----------------------------------------------------------- 结果头部
    def _render_header(self):
        groups = self._visible_groups()
        releasable = all(self.groups[gi]["reason"] == "hash" for gi in groups)
        texts = ("发现 ", "%d" % len(groups),
                 " 组重复 · %s " % ("可释放" if releasable else "最多可释放"),
                 human_size(sum(self.groups[gi]["waste"] for gi in groups)))
        for label, text in zip(self.stat_labels, texts):
            label.configure(text=text)
        self.stat_labels[3].configure(foreground=self.p.accent_text)

        counts = {"all": len(self.groups)}
        for group in self.groups:
            counts[group["reason"]] = counts.get(group["reason"], 0) + 1
        filter_texts = ["%s (999+)" % title for _kind, title in FILTERS]
        for kind, btn in self.filter_buttons:
            variant = "standard" if kind == self.filter_kind else "subtle"
            btn.configure(text="%s (%d)" % (dict(FILTERS)[kind], counts.get(kind, 0)),
                          style=self.t.button_style(variant, filter_texts, self.px(26), "card"))
        self._sync_fold_button(groups)

    def _sync_fold_button(self, groups=None):
        groups = self._visible_groups() if groups is None else groups
        opened = any(self.open_state.get(id(self.groups[gi]), True) for gi in groups)
        self.btn_fold.configure(text=FOLD_BUTTONS[0] if opened else FOLD_BUTTONS[1])

    def _set_filter(self, kind):
        self.filter_kind = kind
        self._render_header()
        self._render_tree()

    def _on_search_changed(self, *_args):
        if self._search_job:
            self.root.after_cancel(self._search_job)
        self._search_job = self.root.after(160, self._apply_search)

    def _apply_search(self):
        self._search_job = None
        if self.pane_kind != "results":
            return
        self.search = self.var_search.get().strip().lower()
        self._render_tree()

    # ----------------------------------------------------------- 结果树
    def _visible_groups(self):
        return [gi for gi, g in enumerate(self.groups)
                if self.filter_kind == "all" or g["reason"] == self.filter_kind]

    @staticmethod
    def _keeper(group, policy):
        """按「保留」策略挑出建议保留的那个文件。"""
        files = group["files"]
        if policy == "newest":
            return min(files, key=lambda f: (-f["mtime"], len(f["path"]), f["path"]))
        if policy == "short_name":
            return min(files, key=lambda f: (len(f["name"]), f["mtime"], len(f["path"]), f["path"]))
        if policy == "short_path":
            return min(files, key=lambda f: (len(f["path"]), f["mtime"], f["path"]))
        return files[0]          # 核心已经把最早修改的排在最前面

    def _order(self, group):
        """显示顺序：建议保留的放第一行，其余按修改时间从早到晚。"""
        keeper = self._keeper(group, self.settings["keep"])
        return [keeper] + [f for f in group["files"] if f is not keeper]

    def _suggest(self, group, policy=None):
        """建议删除的文件：除了建议保留的那一个，其余都算。"""
        keeper = self._keeper(group, policy or self.settings["keep"])
        return [f["path"] for f in group["files"] if f is not keeper]

    def _on_keep_policy(self):
        """换了「保留」策略：还没被用户改动过的组，按新策略重新勾选。"""
        previous, self._last_keep_policy = self._last_keep_policy, self.settings["keep"]
        for group in self.groups:
            paths = set(f["path"] for f in group["files"])
            if self.checked & paths == set(self._suggest(group, previous)):
                self.checked = (self.checked - paths) | set(self._suggest(group))
        self._render_tree()
        self._sync_actions()

    def _render_tree(self):
        if self.pane_kind != "results":
            return
        tree, t = self.tree, self.t
        first = tree.yview()[0]
        tree.delete(*tree.get_children())
        self.item_path.clear()
        self.item_group.clear()
        self.group_item.clear()
        self.group_ids.clear()
        self.rows = {}
        needle = self.search
        for gi in self._visible_groups():
            group = self.groups[gi]
            files = [f for f in self._order(group) if not needle or needle in f["path"].lower()]
            if not files:
                continue
            identical = group["reason"] == "hash"
            gid = tree.insert(
                "", "end", open=self.open_state.get(id(group), True),
                text="%s · %d 个文件" % (REASON_TITLE[group["reason"]], len(group["files"])),
                values=("", "%s %s" % ("可释放" if identical else "最多可释放",
                                       human_size(group["waste"])), "", ""),
                tags=("group_%s" % group["reason"],))
            self.group_item[gi] = gid
            self.group_ids.add(gid)
            self.item_group[gid] = gi
            self.rows[gi] = []
            for f in files:
                iid = tree.insert(gid, "end", text=f["name"],
                                  values=(human_size(f["size"]), _fmt_mtime(f["mtime"]),
                                          _relative_folder(os.path.dirname(f["path"]),
                                                           self.stats.get("folder"))),
                                  tags=("plain",))
                self.rows[gi].append((iid, f))
                self.item_path[iid] = f
                self.item_group[iid] = gi
                self.size_of[f["path"]] = f["size"]
            self._paint_group(gi)
        tree.yview_moveto(first)
        self._place_no_match()
        self._sync_fold_button()
        self._select_path(self.selected_path)

    def _place_no_match(self):
        """重新摆一次列表和滚动条；一行都没有时居中显示一句提示。"""
        self._layout_list()
        if self.rows:
            self.no_match.place_forget()
        else:
            shift = -self.px(DETAIL_WIDTH) // 2 if self.detail_shown else 0     # 让开详情面板
            self.no_match.place(relx=0.5, x=shift, rely=0.58, anchor="center")

    def _paint_group(self, gi):
        """刷新一组的行：每个文件的勾选框，以及组标题上的三态勾选框。"""
        tree, t = self.tree, self.t
        group = self.groups[gi]
        keeper = self._keeper(group, self.settings["keep"])
        for iid, f in self.rows.get(gi, ()):
            checked = f["path"] in self.checked
            tree.item(iid, image=t.image("check_on" if checked else "check_off"),
                      tags=("checked" if checked else "keeper" if f is keeper else "plain",))
        suggested = self._suggest(group)
        hit = sum(1 for path in suggested if path in self.checked)
        state = "off" if not hit else "on" if hit == len(suggested) else "mixed"
        gid = self.group_item.get(gi)
        if gid:
            opened = "open" if tree.item(gid, "open") else "closed"
            tree.item(gid, image=t.image("group_%s_%s" % (opened, state)))

    def _toggle_open(self, gid):
        group = self.groups[self.item_group[gid]]
        opened = not self.tree.item(gid, "open")
        self.open_state[id(group)] = opened
        self.tree.item(gid, open=opened)
        self._paint_group(self.item_group[gid])
        self._sync_fold_button()

    def _expand_all(self):
        groups = self._visible_groups()
        opened = any(self.open_state.get(id(self.groups[gi]), True) for gi in groups)
        for gi in groups:
            group = self.groups[gi]
            self.open_state[id(group)] = not opened
            gid = self.group_item.get(gi)
            if gid:
                self.tree.item(gid, open=not opened)
                self._paint_group(gi)
        self._sync_fold_button(groups)

    def _select_path(self, path):
        if not path:
            return
        for iid, f in self.item_path.items():
            if f["path"] == path:
                self.tree.selection_set(iid)
                self.tree.focus(iid)
                self.tree.see(iid)
                return

    # --------------------------------------------------------- 勾选操作
    def _toggle_paths(self, paths, value=None):
        """value 为 None 时翻转；True 全部勾上；False 全部取消。"""
        wanted = set(paths)
        if value is None:
            self.checked ^= wanted
        elif value:
            self.checked |= wanted
        else:
            self.checked -= wanted
        touched = {gi for gi, rows in self.rows.items() if any(f["path"] in wanted for _i, f in rows)}
        for gi in touched:
            self._paint_group(gi)
        self._sync_actions()
        self._queue_detail()

    def _toggle_group(self, gi):
        """组标题上的勾选框：还没按建议勾就全部勾上，已经有勾选就整组保留。"""
        suggested = self._suggest(self.groups[gi])
        checked = any(path in self.checked for path in suggested)
        self._toggle_paths(suggested, not checked)

    def select_suggested(self):
        """每组保留一个（按「保留」策略挑），其余全部勾选。"""
        for group in self.groups:
            self.checked.update(self._suggest(group))
        self._rerender_after_selection("已按建议勾选：每组保留一个，其余待删除。")

    def clear_selection(self):
        if not self.checked:
            return
        self.checked.clear()
        self._rerender_after_selection("已清空勾选，不会删除任何文件。")

    def invert_selection(self):
        """反选：已勾选的取消，没勾选的勾上。"""
        every = set(f["path"] for g in self.groups for f in g["files"])
        self.checked = every - self.checked
        self._rerender_after_selection("已反选。")

    def _rerender_after_selection(self, message):
        for gi in self.rows:
            self._paint_group(gi)
        self._sync_actions()
        self._queue_detail()
        self._status(message, transient=True)

    # ----------------------------------------------------------- 详情面板
    def _queue_detail(self):
        """选中变化时会有很多次通知，合并到空闲时刷新一次。"""
        if self._detail_job:
            return
        self._detail_job = self.root.after_idle(self._refresh_detail)

    def _refresh_detail(self):
        self._detail_job = None
        detail = getattr(self, "detail", None)
        if detail is None or not detail.winfo_exists() or detail.winfo_manager() != "place":
            return
        for child in detail.winfo_children():
            child.destroy()
        self.thumb_area = None
        self._thumb_path = None
        self._detail_height = detail.winfo_height()
        t, p, px = self.t, self.p, self.px
        box = tk.Frame(detail, bg=p.card)
        box.pack(fill="both", expand=True, padx=px(16), pady=px(14))
        selected = self.tree.selection()
        first = selected[0] if selected else None
        if first in self.item_path:
            self.selected_path = self.item_path[first]["path"]
            self._detail_file(box, self.item_path[first], self.item_group.get(first))
            return
        self.selected_path = None
        if first in self.group_ids:
            self._detail_group(box, self.item_group[first])
        else:
            ttk.Label(box, text="选中一个文件，这里会显示预览和详细信息。",
                      style="CardMuted.TLabel", wraplength=px(250), justify="left").pack(
                          anchor="nw", pady=(px(20), 0))

    def _detail_file(self, box, rec, gi):
        t, p, px = self.t, self.p, self.px
        group = self.groups[gi] if gi is not None else None
        if group is not None:
            ttk.Label(box, text=REASON_TITLE[group["reason"]], style="CardMuted.TLabel",
                      foreground=p.ident if group["reason"] == "hash" else p.similar).pack(anchor="w")
        side = self._preview_height()
        self.thumb_area = None
        if side:
            area = w.Card(box, t, fill=p.preview_bg, stroke=False, radius=px(6), outer=p.card,
                          width=px(268), height=side)
            area.pack(fill="x", pady=(px(8), 0))
            # 图直接画在画布上：画布会把它裁在自己的范围里，所以预览区比图矮也不会溢出
            self.thumb_area = area
            self._thumb_item = area.create_image(px(134), side // 2, image=t.image("doc"))
            self._show_thumb(rec["path"])

        ttk.Label(box, text=rec["name"], style="CardTitle.TLabel", wraplength=px(268)).pack(
            fill="x", pady=(px(12), px(2)))
        ttk.Label(box, text="%s · %s" % (file_type_name(rec["path"]), human_size(rec["size"])),
                  style="CardMuted.TLabel", wraplength=px(268)).pack(anchor="w")

        if group is not None and rec is self._keeper(group, self.settings["keep"]):
            state, style = "建议保留这个文件", "CardOk.TLabel"
        elif rec["path"] in self.checked:
            state, style = "已勾选，将被删除", "CardDanger.TLabel"
        else:
            state, style = "保留，不删除", "CardMuted.TLabel"
        ttk.Label(box, text=state, style=style).pack(anchor="w", pady=(px(4), 0))

        rows = [("修改时间", time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(rec["mtime"]))),
                ("位置", _relative_folder(os.path.dirname(rec["path"]), self.stats.get("folder")))]
        if rec.get("hash"):
            rows.append(("SHA-256", rec["hash"][:16] + "…"))
        grid = tk.Frame(box, bg=p.card)
        grid.pack(fill="x", pady=(px(10), 0))
        for row, (key, value) in enumerate(rows):
            ttk.Label(grid, text=key, style="CardFaint.TLabel", anchor="nw").grid(
                row=row, column=0, sticky="nw", pady=(0, px(4)))
            ttk.Label(grid, text=value, style="CardMuted.TLabel", wraplength=px(190),
                      justify="left").grid(row=row, column=1, sticky="nw", padx=(px(12), 0),
                                           pady=(0, px(4)))

        actions = tk.Frame(box, bg=p.card)
        actions.pack(fill="x", pady=(px(12), 0))
        path = rec["path"]
        for text, action in (("打开", lambda: open_file(path, self.root)),
                             ("所在位置", lambda: reveal_in_explorer(path, self.root)),
                             ("复制路径", lambda: self._copy_path(path))):
            t.button(actions, text, small=True, command=action).pack(side="left", padx=(0, px(6)))

    def _preview_height(self):
        """预览区的高度：窗口矮的时候先让位给下面的文字，再矮就不显示预览。"""
        px = self.px
        spare = self.detail.winfo_height() - px(252)
        if spare >= px(200):
            return px(200)
        return spare if spare >= px(96) else 0

    def _detail_group(self, box, gi):
        t, p, px = self.t, self.p, self.px
        group = self.groups[gi]
        identical = group["reason"] == "hash"
        ttk.Label(box, text=REASON_TITLE[group["reason"]], style="CardTitle.TLabel",
                  foreground=p.ident if identical else p.similar).pack(anchor="w")
        ttk.Label(box, text="%d 个文件 · %s %s" % (
            len(group["files"]), "可释放" if identical else "最多可释放",
            human_size(group["waste"])), style="CardMuted.TLabel").pack(anchor="w", pady=(px(4), px(12)))
        ttk.Label(box, text=("这些文件的内容逐字节相同，保留其中任意一份即可，"
                             "其余的删掉不会丢数据。" if identical else
                             "这些文件只是名字相近，内容很可能并不相同，所以默认没有勾选。"
                             "请逐个确认后再决定删哪些。"),
                  style="CardMuted.TLabel", wraplength=px(260), justify="left").pack(anchor="w")

        actions = tk.Frame(box, bg=p.card)
        actions.pack(fill="x", pady=(px(16), 0))
        suggested = self._suggest(group)
        applied = all(path in self.checked for path in suggested)
        t.button(actions, "整组保留" if applied else "勾选其余 %d 个" % len(suggested), small=True,
                 command=lambda: self._toggle_group(gi)).pack(side="left")

    def _show_thumb(self, path):
        """显示预览图；没取过的先放个占位，结果从后台回来再换上。"""
        if self.thumb_area is None:
            return
        state = self._thumbs.get(path, 0)
        if state == 0:
            self._thumb_seq = self.loader.request(path)
            self._thumb_path = path
            image = self.t.image("doc")
        else:
            image = state or self.t.image("doc")
        self.thumb_area.itemconfigure(self._thumb_item, image=image)

    def _msg_thumb(self, seq, path, data):
        if seq != self.loader.latest:
            return
        photo = None
        if data:
            photo = tk.PhotoImage(data=data, format="png", master=self.root)
            if len(self._thumbs) > 120:      # 每张预览图在内存里约半 MB，别攒太多
                self._thumbs.clear()
        self._thumbs[path] = photo
        area = self.thumb_area
        if self._thumb_path == path and area is not None and area.winfo_exists():
            area.itemconfigure(self._thumb_item, image=photo or self.t.image("doc"))

    def _copy_path(self, path):
        self.root.clipboard_clear()
        self.root.clipboard_append(path)
        self._status("已复制完整路径。", transient=True)

    # ----------------------------------------------------------- 树的交互
    def _bind_tree(self):
        tree = self.tree
        tree.bind("<Button-1>", self._on_tree_click, add="+")
        tree.bind("<Double-1>", self._on_tree_double, add="+")
        tree.bind("<Button-3>", self._on_tree_popup, add="+")
        tree.bind("<<TreeviewSelect>>", lambda _e: self._queue_detail())
        tree.bind("<space>", self._on_tree_space, add="+")
        tree.bind("<Return>", self._on_tree_return, add="+")

    def _image_hit(self, event):
        """点击是不是落在一行的图片上（组标题的箭头和勾选框，或文件行的勾选框）。

        返回 (行的 iid, 距图片左缘的像素数)；不在图片上返回 None。
        第 0 列的图片和文字都属于 "tree" 区域，所以要看具体元素。
        """
        tree = self.tree
        iid = tree.identify_row(event.y)
        if iid is None or tree.identify_element(event.x, event.y) != "image":
            return None
        box = tree.bbox(iid, "#0")
        return (iid, event.x - box[0]) if box else None

    def _on_tree_click(self, event):
        """点箭头展开/折叠，点勾选框勾选，其余位置照常是选中。"""
        hit = self._image_hit(event)
        if hit is None or self.busy:
            return
        iid, offset = hit
        px = self.px
        if iid in self.group_ids:
            if offset < px(ARROW_SIZE):
                self._toggle_open(iid)
            elif px(ARROW_SIZE + 4) <= offset < px(GROUP_IMAGE):
                self._toggle_group(self.item_group[iid])
            else:
                return
        elif offset < px(CHECK_SIZE):
            self._toggle_paths([self.item_path[iid]["path"]])
        else:
            return
        return "break"      # 已经处理了，不要再当成「选中这一行」

    def _on_tree_double(self, event):
        if self._image_hit(event) is not None:
            # 双击落在勾选框或箭头上：Tk 把第二次点击报成了双击，按单击处理，不要打开文件
            return self._on_tree_click(event)
        iid = self.tree.identify_row(event.y)
        if iid is None or self.busy:
            return
        if iid in self.group_ids:
            self._toggle_open(iid)
        elif iid in self.item_path:
            open_file(self.item_path[iid]["path"], self.root)
        return "break"

    def _on_tree_space(self, _event):
        if not self.busy:
            self._toggle_paths([f["path"] for f in self._selected_records()])
        return "break"

    def _on_tree_return(self, _event):
        records = self._selected_records()
        if records:
            open_file(records[0]["path"], self.root)
        return "break"

    def _selected_records(self):
        return [self.item_path[iid] for iid in self.tree.selection() if iid in self.item_path]

    def _on_tree_popup(self, event):
        iid = self.tree.identify_row(event.y)
        if iid is None or self.busy:
            return
        if iid not in self.tree.selection():
            self.tree.selection_set(iid)
        self.tree.focus(iid)
        menu = self.t.menu(self.tree)
        records = self._selected_records()
        if records:
            paths = [f["path"] for f in records]
            path = paths[0]
            checked = any(p in self.checked for p in paths)
            menu.add_command(label="打开", command=lambda: open_file(path, self.root))
            menu.add_command(label="在资源管理器中显示",
                             command=lambda: reveal_in_explorer(path, self.root))
            menu.add_command(label="复制完整路径", command=lambda: self._copy_path(path))
            menu.add_separator()
            menu.add_command(label="取消勾选" if checked else "勾选",
                             command=lambda: self._toggle_paths(paths, not checked))
        if iid in self.group_ids:
            if records:
                menu.add_separator()
            suggested = self._suggest(self.groups[self.item_group[iid]])
            menu.add_command(label="勾选其余（保留第一个）",
                             command=lambda: self._toggle_paths(suggested, True))
            menu.add_command(label="整组保留", command=lambda: self._toggle_paths(suggested, False))
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    # --------------------------------------------------------------- 扫描
    def on_browse(self):
        start = self.var_folder.get().strip() or os.path.expanduser("~")
        if not os.path.isdir(start):
            start = os.path.expanduser("~")
        folder = filedialog.askdirectory(title="选择要检查的文件夹", initialdir=start,
                                         mustexist=True, parent=self.root)
        if folder:
            self.var_folder.set(os.path.normpath(folder))
            self.path_field.set_stroke(None)
            self._status("已选择文件夹，按「开始扫描」或 F5 开始。", transient=True)

    def on_scan(self):
        if self.task == "scan":
            self._cancel_scan()
            return
        if self.busy:
            return
        folder = self.var_folder.get().strip().strip('"')
        if not folder:
            self._status("请先选择要检查的文件夹。", transient=True)
            self.path_field.set_stroke(self.p.danger)
            self.path_field.entry.focus_set()
            return
        if not os.path.isdir(folder):
            messagebox.showerror(APP_TITLE, "文件夹不存在或无法访问：\n" + folder, parent=self.root)
            return
        if not self.var_hash.get() and not self.var_name.get():
            messagebox.showinfo(APP_TITLE, "「内容相同」和「文件名相似」至少要打开一个。",
                                parent=self.root)
            return
        folder = os.path.abspath(folder)
        self.var_folder.set(folder)
        self.path_field.set_stroke(None)
        self.settings.update(folder=folder, recursive=self.var_recursive.get(),
                             hash=self.var_hash.get(), name=self.var_name.get(),
                             skip_system=self.var_skip_system.get())
        save_settings(self.settings)

        self.groups, self.checked, self.open_state, self.size_of = [], set(), {}, {}
        self.filter_kind, self.search, self.selected_path, self.notice = "all", "", None, None
        self.var_search.set("")
        self._last_keep_policy = self.settings["keep"]
        self._speed_samples = []
        self._hash_stage, self._hash_files, self._hash_cur = None, 0, None
        self._scan_folder = folder
        self.cancel_flag.clear()
        self._set_pane("scan", self._pane_scan)
        self._set_busy("scan")
        self.scan_thread = threading.Thread(
            target=self._scan_worker, name="scan", daemon=True,
            args=(folder, self.var_recursive.get(), self.var_hash.get(), self.var_name.get(),
                  self.settings["threshold"] / 100.0, self.settings["min_size"],
                  self.var_skip_system.get()))
        self.scan_thread.start()

    def _scan_worker(self, *args):
        q, state = self.msg_queue, {"stage": None, "time": 0.0}

        def progress(stage, done, total, cur):
            now = time.monotonic()
            if stage != state["stage"] or now - state["time"] > 0.06 or stage == "done":
                state["stage"], state["time"] = stage, now
                q.put(("progress", stage, done, total, cur))

        started = time.monotonic()
        try:
            result = scan_folder(*args, progress=progress, cancel=self.cancel_flag.is_set)
            q.put(("done", result, time.monotonic() - started))
        except ScanCancelled:
            q.put(("cancelled",))
        except Exception as e:  # 扫描出错也要让界面恢复可用
            q.put(("error", str(e) or e.__class__.__name__))

    def _cancel_scan(self):
        if self.task != "scan" or self.cancel_flag.is_set():
            return
        self.cancel_flag.set()
        if self.pane_kind == "scan":
            self.scan_title.configure(text="正在停止…")
            self.btn_cancel_scan.state(["disabled"])

    def _set_busy(self, task):
        """后台任务开始/结束：禁用（或恢复）会改变扫描条件的控件。"""
        self.task = task
        busy = task is not None
        for widget in (self.btn_browse, self.sw_recursive, self.sw_hash, self.sw_name, self.sw_system):
            widget.state(["disabled" if busy else "!disabled"])
        self.path_field.entry.configure(state="disabled" if busy else "normal")
        self.btn_scan.configure(text=SCAN_BUTTONS[1 if task == "scan" else 0])
        # 删除进行中不能换主题：重建窗口会让删除线程手里的窗口句柄失效
        self.menu_theme.state(["disabled" if task == "delete" else "!disabled"])
        self._sync_options()
        self._sync_actions()

    def _msg_progress(self, stage, done, total, cur):
        if self.pane_kind != "scan":
            return
        bar = self.scan_bar
        if stage == "collect":
            bar.set(None)
            self.scan_title.configure(text="正在收集文件")
            self.scan_line1.configure(text="已发现 %d 个文件" % done)
            self.scan_line2.configure(text=_short(os.path.basename(cur), 46) if cur else "")
        elif stage in ("hash", "verify"):
            bar.set(done / total if total else 1.0)
            if stage != self._hash_stage:        # 换了阶段：计数和测速都从头来
                self._hash_stage, self._hash_cur, self._hash_files = stage, None, 0
                self._speed_samples = []
            self.scan_title.configure(
                text="正在比对文件内容" if stage == "hash" else "正在逐字节确认")
            if cur != self._hash_cur:
                self._hash_cur, self._hash_files = cur, self._hash_files + 1
            now = time.monotonic()
            self._speed_samples.append((now, done))
            while len(self._speed_samples) > 2 and now - self._speed_samples[0][0] > 2.0:
                self._speed_samples.pop(0)
            t0, d0 = self._speed_samples[0]
            # 采样不满半秒不算速度：刚卡过一下（休眠唤醒、大文件读完）之后的瞬时值没有意义
            speed = (done - d0) / (now - t0) if now - t0 >= 0.5 else 0.0
            self.scan_line1.configure(text="%d%% · 已读取 %s / 共 %s · 第 %d 个文件" % (
                int(done * 100 / total) if total else 0, human_size(done), human_size(total),
                self._hash_files))
            self.scan_line2.configure(text=" · ".join(part for part in (
                _short(os.path.basename(cur), 46) if cur else "",
                "%s/秒" % human_size(speed) if speed else "",
                "预计剩余 %s" % fmt_elapsed((total - done) / speed) if speed > 100000 else ""
            ) if part))
        elif stage == "name":
            bar.set(None)
            self.scan_title.configure(text="正在比对文件名")
            self.scan_line1.configure(text="找出名字相同或相近的文件")
            self.scan_line2.configure(text="")
        elif stage == "done":
            bar.set(1.0)

    def _msg_done(self, result, elapsed):
        self._set_busy(None)
        self.groups = result["groups"]
        self.open_state = {id(g): True for g in self.groups}
        self.stats = {"folder": self._scan_folder, "elapsed": elapsed,
                      "total_files": result["total_files"], "unreadable": result["unreadable"],
                      "cloud_only": result["cloud_only"]}
        # 内容完全相同的组按建议预先勾好；只是名字相似的组默认不动，等用户自己确认
        for group in self.groups:
            if group["reason"] == "hash":
                self.checked.update(self._suggest(group))
        unreadable = self.stats["unreadable"]
        if not self.groups:
            notes = ["共检查 %d 个文件 · 用时 %s" % (self.stats["total_files"], fmt_elapsed(elapsed))]
            if unreadable:
                notes[0] += " · %d 个文件无法读取，已跳过" % unreadable
            if self.stats["cloud_only"]:
                notes.append("另有 %d 个文件只存在于云端，没有比对内容，以免触发下载。"
                             % self.stats["cloud_only"])
            self.notice = ("ok", "没有发现重复文件", notes)
            self._set_pane("notice", lambda: self._pane_notice(*self.notice))
            self._status("没有发现重复文件。")
        else:
            self.notice = None
            self._set_pane("results", self._pane_results)
            self._status("共检查 %d 个文件，用时 %s%s" % (
                self.stats["total_files"], fmt_elapsed(elapsed),
                " · %d 个文件无法读取" % unreadable if unreadable else ""))
        self._sync_actions()

    def _msg_cancelled(self):
        self._set_busy(None)
        self.notice = ("muted", "已停止扫描", ["文件没有任何改动。"])
        self._set_pane("notice", lambda: self._pane_notice(*self.notice))
        self._status("已停止扫描。")

    def _msg_error(self, text):
        self._set_busy(None)
        self.notice = ("danger", "扫描出错", [text])
        self._set_pane("notice", lambda: self._pane_notice(*self.notice))
        self._status("扫描出错。")

    # --------------------------------------------------------------- 删除
    def on_delete(self):
        if self.busy:
            return
        paths = sorted(self.checked)
        if not paths:
            self._status("还没有勾选任何文件。点文件名前面的方框即可勾选。", transient=True)
            return
        permanent = self.var_permanent.get()
        verb = "永久删除" if permanent else "移入回收站"
        size = sum(self.size_of.get(path, 0) for path in paths)
        checked_groups = [g for g in self.groups if any(f["path"] in self.checked for f in g["files"])]
        similar = sum(1 for g in checked_groups if g["reason"] == "name"
                      for f in g["files"] if f["path"] in self.checked)
        wiped = sum(1 for g in checked_groups if all(f["path"] in self.checked for f in g["files"]))
        system = sum(1 for path in paths if is_system_path(path))

        lines = ["即将把 %d 个文件%s，可释放约 %s。" % (len(paths), verb, human_size(size)), ""]
        if similar:
            lines.append("⚠ 其中 %d 个只是「名称相似」，内容可能并不相同。" % similar)
        if wiped:
            lines.append("⚠ 有 %d 组重复文件的每一份都被勾选了，"
                         "删完后这些组一个副本都不剩。" % wiped)
        if system:
            lines.append("⚠ 有 %d 个文件位于系统目录（Windows / Program Files），"
                         "删除后可能影响系统或软件。" % system)
        if similar or wiped or system:
            lines.append("")
        lines.append("将删除：")
        lines += ["    " + os.path.basename(path) for path in paths[:8]]
        if len(paths) > 8:
            lines.append("    …… 还有 %d 个" % (len(paths) - 8))
        lines += ["", "确定继续吗？"]
        dangerous = permanent or similar or wiped or system
        if not messagebox.askyesno(APP_TITLE + " - 请确认", "\n".join(lines), parent=self.root,
                                   icon="warning" if dangerous else "question",
                                   default=messagebox.NO if dangerous else messagebox.YES):
            self._status("已取消，文件没有改动。", transient=True)
            return
        if permanent and not messagebox.askyesno(
                APP_TITLE + " - 再确认一次", "永久删除的文件无法恢复。\n\n真的要继续吗？",
                parent=self.root, icon="warning", default=messagebox.NO):
            self._status("已取消，文件没有改动。", transient=True)
            return

        self._set_busy("delete")
        self._delete_verb = verb
        self._status("正在%s，请稍候…" % verb)
        threading.Thread(target=self._delete_worker, name="delete", daemon=True,
                         args=(paths, not permanent, window_handle(self.root))).start()

    def _delete_worker(self, paths, to_trash, hwnd):
        last = [0.0]

        def progress(done, total, _path):
            # 整批送回收站是一步到位的；只有逐个重试时才会一个个地报进度
            now = time.monotonic()
            if now - last[0] > 0.1 or done == total:
                last[0] = now
                self.msg_queue.put(("delete_progress", done, total))

        try:
            result = delete_files(paths, to_trash=to_trash, hwnd=hwnd, progress=progress)
        except Exception as e:  # 删除线程绝不能悄悄死掉，否则界面会一直等下去
            result = {"deleted": [], "failed": {p: str(e) for p in paths}, "cancelled": False}
        self.msg_queue.put(("deleted", to_trash, result))

    def _msg_delete_progress(self, done, total):
        self.lbl_status.configure(text="正在%s %d / %d…" % (self._delete_verb, done, total))

    def _msg_deleted(self, to_trash, result):
        self._set_busy(None)
        verb = "移入回收站" if to_trash else "永久删除"
        deleted = set(result["deleted"])
        for group in self.groups:
            group["files"] = [f for f in group["files"] if f["path"] not in deleted]
            if len(group["files"]) > 1:        # 整组删光的就不管了，下面会被剔掉
                group["waste"] = _group_waste(group)
        self.groups = [g for g in self.groups if len(g["files"]) > 1]
        self.checked -= deleted
        remaining = len(self.groups)
        if remaining:
            if self.pane_kind == "results":
                self._render_header()
                self._render_tree()
                self._queue_detail()
        else:
            self.notice = ("ok", "重复文件都处理完了",
                           ["%d 个文件已%s。" % (len(deleted), verb)])
            self._set_pane("notice", lambda: self._pane_notice(*self.notice))
            self._sync_actions()
        failed = result["failed"]
        if result["cancelled"]:
            text = "操作已取消：%d 个文件已%s，其余的没有改动。" % (len(deleted), verb)
            messagebox.showinfo(APP_TITLE, text, parent=self.root)
            self._status(text)
        elif failed:
            detail = "\n".join("· %s —— %s" % (os.path.basename(path), reason)
                               for path, reason in list(failed.items())[:10])
            if len(failed) > 10:
                detail += "\n…… 还有 %d 个" % (len(failed) - 10)
            messagebox.showwarning(
                APP_TITLE, "成功%s %d 个文件，%d 个没有删掉。\n\n%s"
                % (verb, len(deleted), len(failed), detail), parent=self.root)
            self._status("%d 个文件已%s，%d 个没有删掉。" % (len(deleted), verb, len(failed)))
        else:
            self._status("%d 个文件已%s%s" % (
                len(deleted), verb, "，重复文件都处理完了。" if not remaining
                else "，还剩 %d 组重复。" % remaining))

    # ------------------------------------------------------------- 消息与收尾
    def _pump(self):
        """主线程定时取后台线程发来的消息：扫描/删除的进度，以及缩略图。

        某条消息处理出错也不能让循环停下来，否则后台之后再发什么界面都不会再更新。
        """
        root = self.root
        try:
            while True:
                try:
                    message = self.msg_queue.get_nowait()
                except queue.Empty:
                    break
                getattr(self, "_msg_" + message[0])(*message[1:])
            while True:
                try:
                    seq, path, data = self.loader.results.get_nowait()
                except queue.Empty:
                    break
                self._msg_thumb(seq, path, data)
        finally:
            if self.root is root:        # 换主题后旧窗口的循环到此为止，新窗口自己会起一个
                try:
                    self.root.after(50, self._pump)
                except tk.TclError:
                    pass                # 窗口已经销毁

    def _watch_system_theme(self):
        """系统切换深浅色时跟着换：每 2 秒看一眼注册表。"""
        changed = self.settings["theme"] == "system" and self.p.dark != th.system_prefers_dark()
        if not changed or self.task == "delete":     # 删除进行中先不换，下一个周期再说
            self.root.after(2000, self._watch_system_theme)
        else:
            self._retheme()                          # 新窗口会自己接着盯着

    def on_close(self):
        if self.busy:
            if not messagebox.askyesno(APP_TITLE, "后台任务还在进行，现在退出吗？", parent=self.root):
                return
            self.cancel_flag.set()
        self._remember_geometry()
        save_settings(self.settings)
        self._close_window()


def _short(text, limit):
    """太长的名字掐掉中间，留着头尾。"""
    if len(text) <= limit:
        return text
    head = limit * 2 // 3
    return text[:head] + "…" + text[-(limit - head - 1):]


def _group_waste(group):
    """这一组还能释放多少空间。"""
    files = group["files"]
    if group["reason"] == "hash":
        return files[0]["size"] * (len(files) - 1)
    return sum(f["size"] for f in files[1:])


def _fmt_mtime(ts):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts))


def _relative_folder(folder, root):
    """文件夹相对扫描根目录的路径；根目录本身留空。"""
    if root:
        try:
            folder = os.path.relpath(folder, root)
        except ValueError:        # 跨盘符等算不出相对路径
            pass
    return "" if folder == "." else folder
