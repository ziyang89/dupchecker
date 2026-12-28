#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
主题：配色、字体、ttk 样式，以及由配色生成的小图
================================================
界面只有 tkinter/ttk，想做出 Windows 11 的观感，办法是把 clam 主题里那些
直角的旧式元素换成自己画的图片元素：圆角按钮、开关、勾选框。
控件本身还是 ttk 的，所以键盘操作、禁用态这些行为都照旧。

换主题 = 用另一份 Palette 重新建一个 Theme。ttk 的样式和元素是全局的，
所以换主题时整个界面会重建（见 app.py）。
"""

import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk

if __package__:
    from . import art
else:  # 以脚本方式直接运行时
    import art

UI_FONT = "Microsoft YaHei UI"
BUTTON_H = 32            # 标准按钮高度（设计像素）
BUTTON_H_SMALL = 26
RADIUS = 4               # 按钮 / 输入框圆角
CARD_RADIUS = 8          # 卡片圆角
BUTTON_PAD_X = 12        # 按钮文字左右内边距
BUTTON_INSET = 3         # 焦点框离按钮边缘的距离


def system_prefers_dark():
    """系统是否启用了深色模式（Windows 10 1607+ / 11）。"""
    try:
        import winreg
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
        return winreg.QueryValueEx(key, "AppsUseLightTheme")[0] == 0
    except OSError:
        return False


def set_dark_titlebar(widget, dark):
    """让标题栏跟随深色模式（Windows 11；老系统会自动忽略）。"""
    try:
        import ctypes
        hwnd = ctypes.windll.user32.GetParent(widget.winfo_id())
        value = ctypes.c_int(1 if dark else 0)
        for attr in (20, 19):          # Win11 用 20，早期预览版用 19
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    ctypes.c_void_p(hwnd), attr, ctypes.byref(value),
                    ctypes.sizeof(value)) == 0:
                break
    except Exception:
        pass


class Palette:
    """一套配色。所有颜色都是 '#rrggbb'，取值对齐 Windows 11 的 Fluent 色板。"""

    def __init__(self, **colors):
        self.__dict__.update(colors)


LIGHT = Palette(
    name="light", dark=False,
    bg="#f3f3f3", card="#ffffff", stroke="#e0e0e0", divider="#ebebeb",
    control="#fbfbfb", control_hover="#f5f5f5", control_pressed="#ececec",
    control_stroke="#d6d6d6", control_stroke_hover="#c8c8c8",
    control_stroke_pressed="#b4b4b4", control_disabled="#f5f5f5",
    control_stroke_disabled="#e8e8e8",
    text="#1b1b1b", text2="#5d5d5d", text3="#9a9a9a",
    accent="#005fb8", accent_hover="#1a6fbe", accent_pressed="#00539a",
    accent_disabled="#b0c7dd", on_accent="#ffffff", on_accent_disabled="#f0f5fa",
    accent_text="#005fb8", accent_soft="#e9f1f9",
    danger="#c42b1c", danger_hover="#b33025", danger_pressed="#95261b",
    danger_disabled="#dcb6b1", on_danger="#ffffff", on_danger_disabled="#fdf3f2",
    danger_text="#c42b1c",
    ok="#0f7b0f",
    ident="#0e6b5c", ident_bg="#e9f4f0",
    similar="#9a5b00", similar_bg="#fdf1df",
    select="#e5eff8", on_select="#1b1b1b",
    track="#d9d9d9", scroll_thumb="#c4c4c4", scroll_thumb_hover="#9f9f9f",
    toggle_off="#8a8a8a", knob_off="#ffffff", knob_on="#ffffff",
    check_box="#ffffff", check_border="#616161",
    menu_bg="#f9f9f9", menu_hover="#e9e9e9", menu_text="#1b1b1b",
    placeholder="#8a8a8a", preview_bg="#f3f3f3",
)

DARK = Palette(
    name="dark", dark=True,
    bg="#202020", card="#2b2b2b", stroke="#3d3d3d", divider="#3a3a3a",
    control="#333333", control_hover="#3b3b3b", control_pressed="#272727",
    control_stroke="#7a7a7a", control_stroke_hover="#8f8f8f",
    control_stroke_pressed="#5a5a5a", control_disabled="#2f2f2f",
    control_stroke_disabled="#3a3a3a",
    text="#ffffff", text2="#cccccc", text3="#7a7a7a",
    accent="#60cdff", accent_hover="#98ecfe", accent_pressed="#4cc2ff",
    accent_disabled="#3c6f80", on_accent="#000000", on_accent_disabled="#16262b",
    accent_text="#60cdff", accent_soft="#27343b",
    danger="#c42b1c", danger_hover="#b33025", danger_pressed="#95261b",
    danger_disabled="#5a302c", on_danger="#ffffff", on_danger_disabled="#9a8784",
    danger_text="#ff99a4",
    ok="#6ccb5f",
    ident="#4cc9b5", ident_bg="#1b322d",
    similar="#f0b35a", similar_bg="#392d15",
    select="#303b40", on_select="#ffffff",
    track="#454545", scroll_thumb="#5a5a5a", scroll_thumb_hover="#808080",
    toggle_off="#6e6e6e", knob_off="#ffffff", knob_on="#000000",
    check_box="#333333", check_border="#d0d0d0",
    menu_bg="#2b2b2b", menu_hover="#3a3a3a", menu_text="#ffffff",
    placeholder="#8a8a8a", preview_bg="#202020",
)

PALETTES = {"light": LIGHT, "dark": DARK}


def _icon_font(root):
    """Windows 自带的图标字体：Win11 是 Segoe Fluent Icons，Win10 退回 Segoe MDL2 Assets。"""
    for name in ("Segoe Fluent Icons", "Segoe MDL2 Assets"):
        if name in tkfont.families(root):
            return name
    return UI_FONT


# 按钮外观：每种状态下 (底色, 描边)，None 表示透明 / 无描边
def _faces(p):
    return {
        "standard": {"rest": (p.control, p.control_stroke),
                     "hover": (p.control_hover, p.control_stroke_hover),
                     "pressed": (p.control_pressed, p.control_stroke_pressed),
                     "disabled": (p.control_disabled, p.control_stroke_disabled)},
        "accent": {"rest": (p.accent, None), "hover": (p.accent_hover, None),
                   "pressed": (p.accent_pressed, None),
                   "disabled": (p.accent_disabled, None)},
        "danger": {"rest": (p.danger, None), "hover": (p.danger_hover, None),
                   "pressed": (p.danger_pressed, None),
                   "disabled": (p.danger_disabled, None)},
        "subtle": {"rest": (None, None), "hover": (p.control_hover, None),
                   "pressed": (p.control_pressed, None), "disabled": (None, None)},
    }


class Theme:
    """一份配色 + 由它生成的图片素材和 ttk 样式。"""

    def __init__(self, root, palette, scale):
        self.root = root
        self.p = palette
        self.s = scale
        self.line = max(1, int(round(scale)))     # 1 物理像素的线，在所有 DPI 下都清晰
        self.icon_font = _icon_font(root)
        self._photo = {}           # 图片素材
        self._styles = {}          # (variant, width, height) -> 按钮样式名
        self._switch_styles = set()
        self._switch_elements = set()     # 各色调的指示器元素只建一次
        self._button_elements = set()   # (variant, width, height)：底图元素只建一次，各表面共用
        self._font = tkfont.Font(root=root, family=UI_FONT, size=-self.px(13))
        self.style = ttk.Style(root)
        self.style.theme_use("clam")
        self._build_images()
        self._build_styles()

    # ------------------------------------------------------------ 尺寸与字体
    def px(self, value):
        """设计像素 -> 实际像素（随 DPI 缩放）。"""
        return int(round(value * self.s))

    def font(self, size, bold=False):
        """负数表示按像素指定字号，这样在不同 DPI 下比例可控。"""
        return (UI_FONT, -self.px(size), "bold") if bold else (UI_FONT, -self.px(size))

    def measure(self, text):
        """一段正文文字的像素宽度。"""
        return self._font.measure(text)

    # ------------------------------------------------------------------ 图片
    def image(self, name):
        return self._photo[name]

    def _img(self, name, raster):
        self._photo[name] = tk.PhotoImage(data=raster.png(), format="png", master=self.root)
        return self._photo[name]

    def corner_image(self, fill, stroke, radius, where):
        """圆角端片（卡片和输入框共用），按颜色和尺寸缓存。"""
        key = "corner_%s_%s_%d_%s" % (fill, stroke, radius, where)
        if key not in self._photo:
            self._img(key, art.corner(radius, art.rgb(fill), art.rgb(stroke), self.line, where))
        return self._photo[key]

    def _build_images(self):
        p, px, c = self.p, self.px, art.rgb
        line = self.line

        # 树里的勾选框
        for name, fill, border, mark in (
                ("off", p.check_box, p.check_border, None),
                ("on", p.accent, None, "check"),
                ("mixed", p.accent, None, "dash")):
            self._img("check_" + name, art.checkbox(
                px(16), px(4), line, c(fill), c(border) if border else None, mark, c(p.on_accent)))

        # 组标题行：展开箭头 + 勾选框合成一张图。Tk 8.6 不支持按 open 状态自动换图，
        # 所以展开/折叠时由程序换成 group_open_* / group_closed_*
        for state, fill, border, mark in (
                ("off", p.check_box, p.check_border, None),
                ("on", p.accent, None, "check"),
                ("mixed", p.accent, None, "dash")):
            box = art.checkbox(px(16), px(4), line, c(fill), c(border) if border else None,
                               mark, c(p.on_accent))
            for name, direction in (("open", "down"), ("closed", "right")):
                row = art.Raster(px(32), px(16))
                row.blit(art.chevron(px(12), direction, c(p.text2)), 0, px(2))
                row.blit(box, px(16), 0)
                self._img("group_%s_%s" % (name, state), row)

        # 开关
        off, on = c(p.toggle_off), c(p.accent)
        self._img("tg_off", art.toggle(px(40), px(20), off, c(p.knob_off)))
        self._img("tg_off_hover", art.toggle(px(40), px(20), off, c(p.knob_off), knob_scale=14 / 12))
        self._img("tg_on", art.toggle(px(40), px(20), on, c(p.knob_on), on=True))
        self._img("tg_on_hover", art.toggle(px(40), px(20), on, c(p.knob_on), on=True, knob_scale=14 / 12))
        self._img("tg_on_danger", art.toggle(px(40), px(20), c(p.danger), c(p.on_danger), on=True))
        self._img("tg_on_danger_hover", art.toggle(px(40), px(20), c(p.danger), c(p.on_danger), on=True,
                                                   knob_scale=14 / 12))
        self._img("tg_off_disabled", art.toggle(px(40), px(20), c(p.control_disabled), c(p.text3)))
        self._img("tg_on_disabled", art.toggle(px(40), px(20), c(p.control_disabled), c(p.text3), on=True))

        # 滑块手柄
        self._img("thumb", art.slider_thumb(px(20), c(p.accent), c(p.card), 0.7))
        self._img("thumb_hover", art.slider_thumb(px(20), c(p.accent), c(p.card), 0.95))
        self._img("thumb_disabled", art.slider_thumb(px(20), c(p.text3), c(p.card), 0.7))

        self._img("magnifier", art.magnifier(px(16), c(p.text2)))
        self._img("folder", art.folder_icon(px(16), c(p.text2)))
        self._img("doc", art.doc_icon(px(48), c(p.divider), c(p.text3)))

    def _image_element(self, name, default, specs=(), **options):
        """新建一个图片元素：default 是默认图，specs 是 [(状态, 图片), ...]。

        ttk 要求默认图排在最前面，后面的「状态 + 图片」按顺序覆盖前面的。
        图片元素不会拉伸，区域比图大时会平铺——所以底图必须和控件一样大。
        """
        args = [default.name]
        for states, image in specs:
            args += [states, image.name]
        rest = []
        for key, value in options.items():
            rest += ["-" + key, value]
        self.root.tk.call("ttk::style", "element", "create", name, "image", args, *rest)

    # ------------------------------------------------------------------ 按钮
    def _surface(self, on):
        """控件所在的面的颜色：'card' 卡片 / 'bg' 窗口底色。

        ttk 会把控件的区域整个填成样式的 background，所以按钮、开关的样式
        必须知道自己放在哪种底色上，否则圆角外和透明处会透出别的颜色。
        """
        return self.p.card if on == "card" else self.p.bg

    def button_style(self, variant, texts, height=None, on="card"):
        """取得（必要时新建）一个圆角按钮样式。

        按钮宽度由 texts（这个按钮可能显示的全部文字）里最宽的一个算出来，
        这样底图和按钮永远一样大，换文字也不会平铺出破图。
        """
        height = height or self.px(BUTTON_H)
        if isinstance(texts, str):
            texts = (texts,)
        # 焦点框元素每边还要占 line 像素，不算进去的话控件会比底图宽出 2px，右缘被平铺出缺口
        width = (max(self.measure(text) for text in texts)
                 + 2 * self.px(BUTTON_PAD_X) + 2 * self.px(BUTTON_INSET) + 2 * self.line)
        key = (variant, width, height, on)
        if key in self._styles:
            return self._styles[key]

        p, c, st = self.p, art.rgb, self.style
        tag = "%s_%dx%d" % (variant, width, height)
        images = {}
        for state, (fill, stroke) in _faces(p)[variant].items():
            name = "btn_" + tag + "_" + state
            if name not in self._photo:
                if fill is None:
                    raster = art.Raster(width, height)          # 全透明
                else:
                    caps = art.round_caps(height, self.px(RADIUS), c(fill),
                                          c(stroke) if stroke else None, self.line)
                    raster = art.fill_rounded(width, height, caps, c(fill),
                                              c(stroke) if stroke else None)
                self._img(name, raster)
            images[state] = self._photo[name]

        element = "Dup.bg." + tag
        if (variant, width, height) not in self._button_elements:
            self._button_elements.add((variant, width, height))
            self._image_element(
                element, images["rest"],
                [("disabled", images["disabled"]),
                 ("!disabled pressed", images["pressed"]),
                 ("!disabled !pressed active", images["hover"])],
                border=(0, 0, 0, 0), sticky="nswe", padding=self.px(BUTTON_INSET))

        foreground, foreground_disabled = {
            "accent": (p.on_accent, p.on_accent_disabled),
            "danger": (p.on_danger, p.on_danger_disabled),
        }.get(variant, (p.text, p.text3))
        surface = self._surface(on)

        name = "Dup.%s.%s.TButton" % (tag, on.capitalize())
        # 焦点框画在离边缘 BUTTON_INSET 的位置（底图元素自带的 padding），才不会被圆角切出去
        st.layout(name, [(element, {"sticky": "nswe", "children": [
            ("Button.focus", {"sticky": "nswe", "children": [
                ("Button.padding", {"sticky": "nswe", "children": [
                    ("Button.label", {"sticky": "nswe"})]})]})]})])
        st.configure(name, font=self.font(13), foreground=foreground, background=surface,
                     padding=(self.px(BUTTON_PAD_X), 0),
                     focuscolor=p.text, focusthickness=self.line)
        st.map(name, foreground=[("disabled", foreground_disabled)],
               background=[("active", surface), ("disabled", surface), ("pressed", surface)])
        self._styles[key] = name
        return name

    def button(self, master, text, variant="standard", command=None, texts=None,
               small=False, on="card", **kw):
        """建一个圆角按钮。

        texts  它可能显示的全部文字，宽度按最宽的算
        on     所在的面：'card'（卡片上）或 'bg'（窗口底色上）
        """
        height = self.px(BUTTON_H_SMALL) if small else None
        btn = ttk.Button(master, text=text, command=command, width=0,
                         style=self.button_style(variant, texts or text, height, on), **kw)
        # 鼠标点按钮时不画焦点框（Win11 的做法）；用 Tab 键移过来时照常显示
        btn.bind("<Button-1>", lambda _e: btn.after_idle(lambda: btn.state(["!focus"])), add="+")
        return btn

    def switch(self, master, text, variable, command=None, on="card", tone="accent"):
        """建一个开关。

        on    所在的面：'card'（卡片上）或 'bg'（窗口底色上）
        tone  打开时的颜色：'accent'，或表示危险的 'danger'（红色）
        """
        return ttk.Checkbutton(master, text=text, variable=variable, command=command,
                               style=self.switch_style(on, tone))

    def switch_style(self, on="card", tone="accent"):
        """开关样式：复选框的骨架 + 自己画的指示器图片。"""
        name = "Dup.Switch%s%s.TCheckbutton" % ("" if tone == "accent" else "Danger",
                                                "" if on == "card" else "Bg")
        if (on, tone) in self._switch_styles:
            return name
        self._switch_styles.add((on, tone))
        p, px, st, g = self.p, self.px, self.style, self._photo
        key = (tone,)
        if key not in self._switch_elements:
            self._switch_elements.add(key)
            danger = tone == "danger"
            self._image_element("Dup.switch." + tone, g["tg_off"], [
                ("selected", g["tg_on_danger" if danger else "tg_on"]),
                ("disabled !selected", g["tg_off_disabled"]),
                ("disabled selected", g["tg_on_disabled"]),
                ("active !disabled !selected", g["tg_off_hover"]),
                ("active !disabled selected",
                 g["tg_on_danger_hover" if danger else "tg_on_hover"]),
            ], padding=(0, 0, px(8), 0))           # 开关和文字之间留 8px
        surface = self._surface(on)
        st.layout(name, [("Switch.focus", {"sticky": "nswe", "children": [
            ("Switch.padding", {"sticky": "nswe", "children": [
                ("Dup.switch." + tone, {"side": "left", "sticky": ""}),
                ("Switch.label", {"side": "left", "sticky": ""}),
            ]})]})])
        st.configure(name, font=self.font(13),
                     foreground=p.danger_text if tone == "danger" else p.text,
                     background=surface, padding=(0, px(6)),
                     focuscolor=p.text, focusthickness=self.line)
        st.map(name, foreground=[("disabled", p.text3)],
               background=[("active", surface), ("disabled", surface), ("pressed", surface)])
        return name

    # ------------------------------------------------------------------ 样式
    def _build_styles(self):
        p, px, st, g = self.p, self.px, self.style, self._photo
        body, small = self.font(13), self.font(12)
        self.root.option_add("*Font", body)
        self.root.option_add("*TButton.width", 0)      # 按内容定宽，而不是默认的 11 个字符

        st.configure(".", background=p.bg, foreground=p.text, font=body,
                     bordercolor=p.stroke, lightcolor=p.control_stroke,
                     darkcolor=p.control_stroke, troughcolor=p.track,
                     selectbackground=p.select, selectforeground=p.on_select,
                     insertcolor=p.text, insertwidth=self.line, borderwidth=0)

        for name, fg, font in (
                ("TLabel", p.text, body), ("Muted.TLabel", p.text2, small),
                ("Faint.TLabel", p.text3, body), ("Danger.TLabel", p.danger_text, body),
                ("Ok.TLabel", p.ok, body), ("Accent.TLabel", p.accent_text, body),
                ("Heading.TLabel", p.text, self.font(16, True)),
                ("Stat.TLabel", p.text, self.font(20, True)),
                ("StatMuted.TLabel", p.text2, body),
                ("StatAccent.TLabel", p.accent_text, self.font(20, True))):
            st.configure(name, background=p.bg, foreground=fg, font=font)
        for name, fg, font in (
                ("Card.TLabel", p.text, body), ("CardMuted.TLabel", p.text2, small),
                ("CardFaint.TLabel", p.text3, small),
                ("CardTitle.TLabel", p.text, self.font(16, True)),
                ("CardDanger.TLabel", p.danger_text, small),
                ("CardOk.TLabel", p.ok, small)):
            st.configure(name, background=p.card, foreground=fg, font=font)
        st.configure("TFrame", background=p.bg)
        st.configure("Card.TFrame", background=p.card)

        # 开关在第一次用到时建（见 switch_style）
        # 滚动条不用 ttk 的：它自带的元素在这种扁平配色下画不出来，见 widgets.ThinBar

        # 结果树：白底、无外框、平面表头。行里不放系统自带的 +/- 指示器，
        # 组标题行的展开箭头是图片的一部分（见 group_open_* / group_closed_*）
        st.layout("Treeview", [("Treeview.field", {"sticky": "nswe", "border": 0, "children": [
            ("Treeview.padding", {"sticky": "nswe", "children": [
                ("Treeview.treearea", {"sticky": "nswe"})]})]})])
        st.layout("Item", [("Treeitem.padding", {"sticky": "nswe", "children": [
            ("Treeitem.image", {"side": "left", "sticky": ""}),
            ("Treeitem.text", {"sticky": "we"})]})])
        st.configure("Treeview", background=p.card, fieldbackground=p.card,
                     foreground=p.text, borderwidth=0, relief="flat",
                     # field 元素总会描一圈边，拦不住，干脆涂成卡片底色
                     bordercolor=p.card, lightcolor=p.card, darkcolor=p.card,
                     rowheight=px(30), font=body, indent=px(34))

        st.layout("Treeview.Heading", [("Treeheading.cell", {"sticky": "nswe", "children": [
            ("Treeheading.padding", {"sticky": "nswe", "children": [
                ("Treeheading.text", {"sticky": "we"})]})]})])
        st.configure("Treeview.Heading", background=p.card, foreground=p.text2,
                     font=small, relief="flat", borderwidth=0, padding=(px(8), px(7)),
                     bordercolor=p.card, lightcolor=p.card, darkcolor=p.card)
        st.map("Treeview.Heading", background=[("active", p.control_hover)],
               foreground=[("active", p.text)])
        st.map("Treeview", background=[("selected", p.select)],
               foreground=[("selected", p.on_select)])

    def configure_tree_tags(self, tree):
        """结果树里各类行的颜色（依赖配色，所以建树的时候要设一次）。"""
        p = self.p
        bold = self.font(13, True)
        tree.tag_configure("group_hash", background=p.ident_bg, foreground=p.ident, font=bold)
        tree.tag_configure("group_name", background=p.similar_bg, foreground=p.similar, font=bold)
        tree.tag_configure("keeper", foreground=p.ok)
        tree.tag_configure("checked", foreground=p.text3)
        tree.tag_configure("plain", foreground=p.text)

    def menu(self, parent):
        """建一个跟随主题的弹出菜单。"""
        p = self.p
        return tk.Menu(parent, tearoff=0, bg=p.menu_bg, fg=p.menu_text,
                       activebackground=p.menu_hover, activeforeground=p.menu_text,
                       bd=0, activeborderwidth=0, font=self.font(13))
