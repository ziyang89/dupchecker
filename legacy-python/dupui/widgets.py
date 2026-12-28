#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
几个用 tkinter 拼出来的组合控件
================================
- Card        圆角卡片（画布画圆角，子控件放在里面）
- RoundField  圆角输入框（画布画圆角和描边，里面是去掉边框的 Entry）
- Progress    细进度条，支持不确定进度的滚动动画
- Slider      细轨道 + 圆形手柄的滑块（ttk 自带的滑块去不掉方框，所以自己画）
- ThinBar     细滚动条（ttk 的滚动条元素在扁平主题下画不出来，所以自己画）
"""

import tkinter as tk

try:
    from . import theme as th
except ImportError:  # 直接以脚本方式运行时
    import theme as th


class Card(tk.Canvas):
    """圆角卡片。圆角画在画布上（带抗锯齿），子控件放在卡片里。

    fill   卡片的填充色
    outer  圆角以外露出来的颜色，默认是窗口底色；卡片嵌在别的卡片上时要改成那一层的颜色
    子控件是直角的，不能压在圆角上，所以离四个角至少要留 radius 的距离；
    贴边的控件（比如列表）底部留出 radius 的空白即可。
    """

    def __init__(self, master, theme, fill=None, stroke=True, radius=None, outer=None, **kw):
        super().__init__(master, highlightthickness=0, bd=0, bg=outer or theme.p.bg, **kw)
        self.theme = theme
        self.fill = fill or theme.p.card
        self.stroke = theme.p.stroke if stroke else None
        self.radius = radius or theme.px(th.CARD_RADIUS)
        self.bind("<Configure>", self._redraw)

    def _redraw(self, _event=None):
        w, h = self.winfo_width(), self.winfo_height()
        r = self.radius
        self.delete("card")
        if w < 2 * r or h < 2 * r:
            return
        self.create_rectangle(0, r, w, h - r, fill=self.fill, outline="", tags="card")
        self.create_rectangle(r, 0, w - r, h, fill=self.fill, outline="", tags="card")
        edge = self.stroke or self.fill
        for coords in ((r, 0, w - r, 0), (r, h - 1, w - r, h - 1),
                       (0, r, 0, h - r), (w - 1, r, w - 1, h - r)):
            self.create_line(*coords, fill=edge, tags="card")
        for where, x, y in (("tl", 0, 0), ("tr", w - r, 0),
                            ("bl", 0, h - r), ("br", w - r, h - r)):
            self.create_image(x, y, anchor="nw", tags="card",
                              image=self.theme.corner_image(self.fill, edge, r, where))
        self.tag_lower("card")


class RoundField(tk.Canvas):
    """圆角输入框：画布负责圆角和描边，里面是去掉边框的 Entry。获得焦点时描边变强调色。

    icon        左侧的小图标（PhotoImage），可为 None
    placeholder 没有内容时显示的灰色提示
    on_change   内容变化时的回调
    """

    def __init__(self, master, theme, variable, placeholder="", icon=None,
                 on_change=None, **kw):
        super().__init__(master, highlightthickness=0, bd=0, bg=theme.p.bg,
                         height=theme.px(th.BUTTON_H), **kw)
        self.theme = theme
        self.variable = variable
        self.fill = theme.p.control
        self.stroke = theme.p.control_stroke
        self.radius = theme.px(th.RADIUS)
        self.focused = False
        self.forced_stroke = None
        self._hint_shown = False

        self._left = theme.px(10)
        if icon is not None:
            self._icon = icon                       # 留着引用，防止图片被回收
            tk.Label(self, image=icon, bg=self.fill, bd=0).place(
                x=self._left, rely=0.5, anchor="w")
            self._left += icon.width() + theme.px(8)

        self.entry = tk.Entry(
            self, textvariable=variable, bd=0, highlightthickness=0, relief="flat",
            bg=self.fill, fg=theme.p.text, insertbackground=theme.p.text,
            insertwidth=theme.px(1), font=theme.font(13),
            disabledbackground=theme.p.control_disabled, disabledforeground=theme.p.text3)
        self._place(self.entry)
        self.hint = tk.Label(self, text=placeholder, bg=self.fill, fg=theme.p.placeholder,
                             bd=0, font=theme.font(13), anchor="w")
        self.hint.bind("<Button-1>", lambda _e: self.entry.focus_set())

        self._sync_hint()
        variable.trace_add("write", self._sync_hint)
        if on_change:
            variable.trace_add("write", lambda *_: on_change())
        self.entry.bind("<FocusIn>", self._on_focus_in, add="+")
        self.entry.bind("<FocusOut>", self._on_focus_out, add="+")
        self.bind("<Configure>", lambda _e: self._redraw())

    def _place(self, widget):
        """占据输入区域：左边给图标留位置，右边留内边距。"""
        widget.place(x=self._left, y=0, relwidth=1.0,
                     width=-(self._left + self.theme.px(10)), relheight=1.0)

    def _sync_hint(self, *_args):
        show = not self.variable.get() and not self.focused
        if show and not self._hint_shown:
            self._place(self.hint)
        elif not show and self._hint_shown:
            self.hint.place_forget()
        self._hint_shown = show

    def _on_focus_in(self, _event):
        self.focused = True
        self._sync_hint()
        self._redraw()

    def _on_focus_out(self, _event):
        self.focused = False
        self._sync_hint()
        self._redraw()

    def set_stroke(self, color=None):
        """强制描边色（比如路径不存在时用红色）；传 None 恢复默认。"""
        self.forced_stroke = color
        self._redraw()

    def _redraw(self, _event=None):
        w, h = self.winfo_width(), self.winfo_height()
        r = self.radius
        self.delete("field")
        if w < 2 * r or h < 2 * r:
            return
        if self.forced_stroke:
            edge = self.forced_stroke
        else:
            edge = self.theme.p.accent if self.focused else self.stroke
        self.create_rectangle(0, r, w, h - r, fill=self.fill, outline="", tags="field")
        self.create_rectangle(r, 0, w - r, h, fill=self.fill, outline="", tags="field")
        for coords in ((r, 0, w - r, 0), (r, h - 1, w - r, h - 1),
                       (0, r, 0, h - r), (w - 1, r, w - 1, h - r)):
            self.create_line(*coords, fill=edge, tags="field")
        for where, x, y in (("tl", 0, 0), ("tr", w - r, 0),
                            ("bl", 0, h - r), ("br", w - r, h - r)):
            self.create_image(x, y, anchor="nw", tags="field",
                              image=self.theme.corner_image(self.fill, edge, r, where))
        self.tag_lower("field")


class Progress(tk.Canvas):
    """细进度条。set(0.0~1.0) 显示确定进度，set(None) 显示滚动动画。"""

    CYCLE_MS = 1800       # 不确定进度一个周期的时长
    SLIDE = 0.5           # 其中「滑过去」占的比例，其余时间停顿
    SPAN = 0.35           # 滑动的那一段占全长的比例

    def __init__(self, master, theme, width, height=None, **kw):
        height = height or theme.px(4)
        super().__init__(master, width=width, height=height, highlightthickness=0, bd=0,
                         bg=theme.p.bg, **kw)
        self.theme = theme
        self.value = 0.0
        self._phase = 0.0
        self._job = None
        self.bind("<Configure>", lambda _e: self._draw())

    def set(self, value):
        """value 是 0.0~1.0 的进度，None 表示不确定进度。"""
        self.value = value
        if value is None and self._job is None:
            self._tick()
        elif value is not None and self._job is not None:
            self.after_cancel(self._job)
            self._job = None
        self._draw()

    def _tick(self):
        self._phase = (self._phase + 16.0 / self.CYCLE_MS) % 1.0
        self._draw()
        self._job = self.after(16, self._tick)

    def _draw(self):
        w = self.winfo_width()
        self.delete("bar")
        if w <= 4:
            return
        self._bar(0, w, self.theme.p.track)
        if self.value is None:
            if self._phase >= self.SLIDE:
                return                                  # 停顿
            start = -self.SPAN + (self._phase / self.SLIDE) * (1.0 + 2 * self.SPAN)
            x0, x1 = int(start * w), int((start + self.SPAN) * w)
            x0, x1 = max(x0, 0), min(x1, w)
        else:
            x0, x1 = 0, int(round(self.value * w))
        if x1 > x0:
            self._bar(x0, x1, self.theme.p.accent)

    def _bar(self, x0, x1, color):
        """两端是半圆的一条；不够一个高度时就画成整圆。"""
        h = self.winfo_height()
        if x1 - x0 >= h:
            self.create_rectangle(x0 + h // 2, 0, x1 - h // 2, h, fill=color, outline="", tags="bar")
            self.create_oval(x0, 0, x0 + h, h, fill=color, outline="", tags="bar")
            self.create_oval(x1 - h, 0, x1, h, fill=color, outline="", tags="bar")
        else:
            self.create_oval(x0, 0, x1, h, fill=color, outline="", tags="bar")


class Slider(tk.Canvas):
    """横向滑块：细轨道 + 圆形手柄。取值 0.0~1.0，支持点击、拖动和方向键。

    command(fraction) 在取值变化时回调。
    configure(state="disabled") 变灰并且不响应操作。
    """

    def __init__(self, master, theme, width, command=None, bg=None, **kw):
        self.thumb = theme.px(20)
        self._disabled = False
        super().__init__(master, width=width, height=self.thumb, bd=0, takefocus=1,
                         bg=bg or theme.p.card, highlightthickness=theme.px(1),
                         highlightbackground=bg or theme.p.card, highlightcolor=theme.p.text3,
                         **kw)
        self.theme = theme
        self.command = command
        self.value = 0.0
        self.hover = False
        self.bind("<Button-1>", self._on_click)
        self.bind("<B1-Motion>", lambda e: self._drag(e))
        self.bind("<ButtonRelease-1>", lambda _e: self._set_hover(False))
        self.bind("<Enter>", lambda _e: self._set_hover(True))
        self.bind("<Leave>", lambda _e: self._set_hover(False))
        self.bind("<Key-Left>", lambda _e: self._step(-0.02))
        self.bind("<Key-Right>", lambda _e: self._step(0.02))
        self.bind("<Configure>", lambda _e: self._draw())

    def configure(self, cnf=None, **kw):
        # Tk 8.6 的画布没有 state 选项，这里自己处理
        if isinstance(cnf, dict) and "state" in cnf:
            kw["state"] = cnf.pop("state")
        state = kw.pop("state", None)
        if state is not None:
            self._disabled = state == "disabled"
            super().configure(takefocus=0 if self._disabled else 1)
            self._draw()
        return super().configure(cnf, **kw) if cnf is not None or kw else super().configure()

    config = configure

    def _fraction(self, x):
        span = self.winfo_width() - self.thumb
        if span <= 0:
            return self.value
        return min(1.0, max(0.0, (x - self.thumb / 2.0) / span))

    def _on_click(self, event):
        if self._disabled:
            return
        self.focus_set()
        self._set_hover(True)
        self.set(self._fraction(event.x), notify=True)

    def _drag(self, event):
        if not self._disabled:
            self.set(self._fraction(event.x), notify=True)

    def _step(self, delta):
        if not self._disabled:
            self.set(self.value + delta, notify=True)

    def _set_hover(self, hover):
        self.hover = hover
        self._draw()

    def set(self, value, notify=False):
        """设置取值；notify=True 时触发回调。"""
        self.value = min(1.0, max(0.0, value))
        self._draw()
        if notify and self.command:
            self.command(self.value)

    def _draw(self):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w <= 0:
            return
        p = self.theme.p
        half, thick = self.thumb / 2.0, self.theme.px(4)
        x = half + self.value * (w - self.thumb)
        mid = h / 2.0
        self.create_line(half, mid, x, mid, fill=p.track if self._disabled else p.accent, width=thick)
        self.create_line(x, mid, w - half, mid, fill=p.track, width=thick)
        if self._disabled:
            image = "thumb_disabled"
        else:
            image = "thumb_hover" if self.hover else "thumb"
        self.create_image(x, mid, image=self.theme.image(image))


class ThinBar(tk.Canvas):
    """细滚动条：轨道就是卡片的底色，只有一枚圆角滑块，鼠标放上去会变粗变深。

    用法和 ttk 的滚动条一样：bar = ThinBar(parent, theme, command=tree.yview)，
    再 tree.configure(yscrollcommand=bar.set)。内容装得下时不画滑块。
    """

    def __init__(self, master, theme, command=None, **kw):
        super().__init__(master, width=theme.px(12), highlightthickness=0, bd=0, takefocus=0,
                         bg=theme.p.card, **kw)
        self.theme = theme
        self.command = command
        self.first, self.last = 0.0, 1.0
        self.active = False          # 鼠标在上面（或正按着）
        self._grab = None            # 拖动时记录抓点离滑块顶多远
        self.bind("<Enter>", lambda _e: self._set_active(True))
        self.bind("<Leave>", lambda _e: self._set_active(False))
        self.bind("<Configure>", lambda _e: self._draw())
        self.bind("<Button-1>", self._on_press)
        self.bind("<B1-Motion>", self._on_drag)

    def set(self, first, last):
        self.first = min(1.0, max(0.0, float(first)))
        self.last = min(1.0, max(0.0, float(last)))
        self._draw()

    def _thumb(self):
        """滑块的 (顶边 y, 长度)；内容装得下时返回 None。"""
        span = self.last - self.first
        height = self.winfo_height()
        if height <= 0 or not 0 < span < 1:
            return None
        length = max(self.theme.px(24), int(round(span * height)))
        return int(round(self.first / (1.0 - span) * (height - length))), length

    def _set_active(self, active):
        if active != self.active:
            self.active = active
            self._draw()

    def _on_press(self, event):
        thumb = self._thumb()
        if thumb is None:
            return
        top, length = thumb
        on_thumb = top <= event.y < top + length
        self._grab = event.y - top if on_thumb else length / 2.0
        self._set_active(True)
        if not on_thumb:
            self._move_to(event.y)           # 点在滑块外面：滑块跳到鼠标处

    def _on_drag(self, event):
        if self._grab is not None:
            self._move_to(event.y)

    def _move_to(self, y):
        thumb = self._thumb()
        if thumb is None:
            return
        _top, length = thumb
        travel = self.winfo_height() - length
        first = (y - self._grab) / travel if travel > 0 else 0.0
        if self.command:
            self.command("moveto", min(1.0, max(0.0, first)))

    def _draw(self):
        self.delete("all")
        thumb = self._thumb()
        if thumb is None:
            return
        top, length = thumb
        t, p = self.theme, self.theme.p
        half = max(2, int(round(3 * t.s))) + (1 if self.active else 0)    # 滑块半宽（像素）
        width = 2 * half
        x = int((self.winfo_width() - width) / 2)
        bottom = top + length
        color = p.scroll_thumb_hover if self.active else p.scroll_thumb
        # 两端是抗锯齿的圆角小图（和卡片的圆角用的是同一种），中间是一段纯色矩形
        for where, cx, cy in (("tl", x, top), ("tr", x + half, top),
                              ("bl", x, bottom - width), ("br", x + half, bottom - width)):
            self.create_image(cx, cy, anchor="nw", tags="thumb",
                              image=t.corner_image(color, color, half, where))
        self.create_rectangle(x, top + half, x + width, bottom - half, fill=color, outline="",
                              tags="thumb")
