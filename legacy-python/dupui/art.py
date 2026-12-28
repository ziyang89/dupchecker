#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
界面素材的纯 Python 渲染
========================
项目不依赖 Pillow 之类的第三方库，所以勾选框、开关、圆角、滑块这些小图都在这里
用代码画出来，编码成 PNG 交给 tkinter 的 PhotoImage。

画法是「有符号距离场」(SDF)：每个形状描述成一个函数 shape(x, y)，返回点到形状边界的
距离，形状内部为负。像素的覆盖率 = 0.5 - 距离，天然带 1px 抗锯齿。
"""

import math
import struct
import zlib


def rgb(color):
    """'#005fb8' -> (0, 95, 184)"""
    h = color.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def encode_png(width, height, rgba):
    """把 RGBA 像素编码成 PNG。"""
    stride = width * 4
    raw = bytearray()
    for y in range(height):
        raw.append(0)                          # 过滤器：None
        raw += rgba[y * stride:(y + 1) * stride]

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b""))


# ----------------------------------------------------------------- 形状（SDF）
def round_rect(x0, y0, x1, y1, radius):
    """圆角矩形。radius = 高度的一半时就是胶囊形。"""
    cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
    hx = max((x1 - x0) / 2.0 - radius, 0.0)
    hy = max((y1 - y0) / 2.0 - radius, 0.0)

    def shape(x, y):
        qx, qy = abs(x - cx) - hx, abs(y - cy) - hy
        return math.hypot(max(qx, 0.0), max(qy, 0.0)) + min(max(qx, qy), 0.0) - radius
    return shape


def circle(cx, cy, radius):
    def shape(x, y):
        return math.hypot(x - cx, y - cy) - radius
    return shape


def polyline(points, width):
    """折线，圆头圆角，用来画对勾之类的线条图形。"""
    segs = list(zip(points, points[1:]))

    def shape(x, y):
        best = 1e9
        for (ax, ay), (bx, by) in segs:
            vx, vy = bx - ax, by - ay
            t = ((x - ax) * vx + (y - ay) * vy) / (vx * vx + vy * vy)
            t = 0.0 if t < 0.0 else (1.0 if t > 1.0 else t)
            d = math.hypot(x - ax - t * vx, y - ay - t * vy)
            if d < best:
                best = d
        return best - width / 2.0
    return shape


def outline(shape, width):
    """沿形状边界的居中描边，用来画圆环之类的线条图形。"""
    def stroked(x, y):
        return abs(shape(x, y)) - width / 2.0
    return stroked


def inset(shape, distance):
    """把形状向内收缩 distance。"""
    def shrunk(x, y):
        return shape(x, y) + distance
    return shrunk


def subtract(shape, hole):
    """从 shape 里挖掉 hole。"""
    def cut(x, y):
        return max(shape(x, y), -hole(x, y))
    return cut


def triangle(ax, ay, bx, by, cx, cy):
    """实心三角形，顶点顺序不限。"""
    gx, gy = (ax + bx + cx) / 3.0, (ay + by + cy) / 3.0

    def side(px, py, x0, y0, x1, y1):
        return ((x1 - x0) * (py - y0) - (y1 - y0) * (px - x0)) / math.hypot(x1 - x0, y1 - y0)

    # 重心一定在内部：用它判断每条边的哪一侧算「里面」
    edges = [((ax, ay), (bx, by)), ((bx, by), (cx, cy)), ((cx, cy), (ax, ay))]
    flips = [-1.0 if side(gx, gy, e[0][0], e[0][1], e[1][0], e[1][1]) >= 0 else 1.0 for e in edges]

    def shape(x, y):
        return max(f * side(x, y, e[0][0], e[0][1], e[1][0], e[1][1])
                   for e, f in zip(edges, flips))
    return shape


class Raster:
    """RGBA 画布。"""

    def __init__(self, width, height):
        self.width, self.height = width, height
        self.px = bytearray(width * height * 4)

    def fill(self, shape, color):
        """把 color 画到 shape 内部，color 是 (r, g, b, a)。"""
        r, g, b, a = color
        px = self.px
        i = 0
        for row in range(self.height):
            y = row + 0.5
            for col in range(self.width):
                cov = 0.5 - shape(col + 0.5, y)
                i += 4
                if cov <= 0.0:
                    continue
                if cov >= 1.0 and a == 255:
                    px[i - 4:i] = bytes((r, g, b, 255))
                    continue
                cov = min(cov, 1.0)
                sa = a * cov / 255.0
                da = px[i - 1] / 255.0
                oa = sa + da * (1.0 - sa)
                keep = da * (1.0 - sa)
                px[i - 4:i] = bytes((
                    int((r * sa + px[i - 4] * keep) / oa + 0.5),
                    int((g * sa + px[i - 3] * keep) / oa + 0.5),
                    int((b * sa + px[i - 2] * keep) / oa + 0.5),
                    int(oa * 255.0 + 0.5),
                ))
        return self

    def solid(self, color, alpha=255):
        self.px = bytearray(bytes((*color[:3], alpha)) * (self.width * self.height))
        return self

    def blit(self, other, x0, y0):
        """把 other 原样盖到 (x0, y0) 上（覆盖，不混合）。"""
        w, h = other.width, other.height
        if w == self.width and h == self.height and x0 == 0 and y0 == 0:
            self.px = bytearray(other.px)
            return self
        for row in range(h):
            a, b = row * w * 4, (row + 1) * w * 4
            dst = ((y0 + row) * self.width + x0) * 4
            self.px[dst:dst + w * 4] = other.px[a:b]
        return self

    def over(self, other, x0, y0):
        """把 other 以 source-over 方式混合到 (x0, y0) 上。"""
        for row in range(other.height):
            a = row * other.width * 4
            for col in range(other.width):
                s = a + col * 4
                sa = other.px[s + 3] / 255.0
                if sa <= 0.0:
                    continue
                d = ((y0 + row) * self.width + x0 + col) * 4
                keep = 1.0 - sa
                self.px[d] = int(other.px[s] * sa + self.px[d] * keep + 0.5)
                self.px[d + 1] = int(other.px[s + 1] * sa + self.px[d + 1] * keep + 0.5)
                self.px[d + 2] = int(other.px[s + 2] * sa + self.px[d + 2] * keep + 0.5)
                self.px[d + 3] = 255
        return self

    def png(self):
        return encode_png(self.width, self.height, self.px)


# ------------------------------------------------------------------- 素材生成
# 尺寸一律以「设计像素」给出，由调用方乘上 DPI 缩放后再传进来。
def checkbox(size, radius, border_width, fill, border, mark=None, mark_color=None):
    """复选框。mark: None / "check" / "dash"（半选）。"""
    r = Raster(size, size)
    box = round_rect(0, 0, size, size, radius)
    if border:
        # 先整体涂描边色、再往里填底色：圆角的抗锯齿像素才不会透出底色形成白边
        r.fill(box, (*border, 255))
        r.fill(inset(box, border_width), (*fill, 255))
    else:
        r.fill(box, (*fill, 255))
    k = size / 16.0
    if mark == "check":
        r.fill(polyline([(4.0 * k, 8.3 * k), (6.9 * k, 11.2 * k), (12.0 * k, 5.2 * k)], 1.7 * k),
              (*mark_color, 255))
    elif mark == "dash":
        r.fill(round_rect(4.5 * k, 7.3 * k, 11.5 * k, 8.7 * k, 0.7 * k), (*mark_color, 255))
    return r


def toggle(width, height, track, knob_color, on=False, border=None, knob_scale=1.0):
    """开关。40x20 的设计尺寸下，滑块直径 12，悬停时放大到 14。"""
    r = Raster(width, height)
    body = round_rect(0, 0, width, height, height / 2.0)
    if border:
        r.fill(body, (*border, 255))
        r.fill(inset(body, max(1, round(height / 20.0))), (*track, 255))
    else:
        r.fill(body, (*track, 255))
    k = height / 20.0
    d = 12.0 * k * knob_scale
    cx = width - 4.0 * k - d / 2.0 if on else 4.0 * k + d / 2.0
    r.fill(circle(cx, height / 2.0, d / 2.0), (*knob_color, 255))
    return r


def round_caps(height, radius, fill, stroke=None, stroke_width=1):
    """圆角矩形的左右两个端片（各 radius 宽），配合 fill_rounded() 拼出任意宽度的按钮底。"""
    inf = 1e6
    whole_left, whole_right = round_rect(0, 0, inf, height, radius), round_rect(-inf, 0, radius, height, radius)
    left, right = Raster(radius, height), Raster(radius, height)
    for cap, shape in ((left, whole_left), (right, whole_right)):
        if stroke:
            cap.fill(shape, (*stroke, 255))
            cap.fill(inset(shape, stroke_width), (*fill, 255))
        else:
            cap.fill(shape, (*fill, 255))
    return left, right


def fill_rounded(width, height, caps, fill, stroke=None):
    """用端片拼出一张完整的圆角矩形。caps 是 round_caps() 的返回值。"""
    radius = caps[0].width
    r = Raster(width, height)
    left, right = caps
    middle_row = bytes((*fill, 255)) * (width - 2 * radius)
    top_row = bytes((*stroke, 255)) * (width - 2 * radius) if stroke else middle_row
    for row in range(height):
        a = row * radius * 4
        b = a + radius * 4
        mid = top_row if stroke and row in (0, height - 1) else middle_row
        r.px[row * width * 4:(row + 1) * width * 4] = left.px[a:b] + mid + right.px[a:b]
    return r


def corner(radius, fill, stroke=None, stroke_width=1, where="tl"):
    """圆角端片（radius x radius），用来把直角的子控件「切」出圆角。

    where: "tl" / "tr" / "bl" / "br"。圆角外是透明的。
    """
    inf = 1e6
    boxes = {
        "tl": (0, 0, inf, inf),
        "tr": (-inf, 0, radius, inf),
        "bl": (0, -inf, inf, radius),
        "br": (-inf, -inf, radius, radius),
    }
    box = round_rect(*boxes[where], radius=radius)
    r = Raster(radius, radius)
    if stroke:
        r.fill(box, (*stroke, 255))
        r.fill(inset(box, stroke_width), (*fill, 255))
    else:
        r.fill(box, (*fill, 255))
    return r


def slider_thumb(size, color, ring, dot_ratio=0.7):
    """滑块手柄：外圈白底 + 强调色圆点。dot_ratio 小一些是常态，大一些是悬停/按下。"""
    r = Raster(size, size)
    c = size / 2.0
    r.fill(circle(c, c, c - 1), (*ring, 255))
    r.fill(circle(c, c, size * dot_ratio / 2.0), (*color, 255))
    return r


def doc_icon(size, color, accent):
    """通用文件图标（拿不到系统缩略图时用）。"""
    r = Raster(size, size)
    k = size / 48.0
    # 纸张：右上角沿斜线切掉一块，再用深一号颜色的三角形表示折角
    sheet = subtract(round_rect(12 * k, 5 * k, 36 * k, 43 * k, 4 * k),
                     triangle(27 * k, 5 * k, 36 * k, 14 * k, 40 * k, 1 * k))
    r.fill(sheet, (*color, 255))
    r.fill(triangle(27 * k, 5 * k, 36 * k, 14 * k, 27 * k, 14 * k), (*accent, 255))
    for y in (22, 28, 34):
        r.fill(round_rect(17 * k, y * k, 31 * k, (y + 2.4) * k, 1.2 * k), (*accent, 255))
    return r


def union(*shapes):
    """几个形状的并集。"""
    def merged(x, y):
        return min(shape(x, y) for shape in shapes)
    return merged


def folder_icon(size, color, stroke_ratio=0.09):
    """文件夹图标。"""
    k = size / 16.0
    body = round_rect(1.5 * k, 4.0 * k, 14.5 * k, 12.5 * k, 1.2 * k)
    tab = round_rect(1.5 * k, 3.0 * k, 6.5 * k, 7.0 * k, 1.2 * k)
    return Raster(size, size).fill(outline(union(body, tab), size * stroke_ratio), (*color, 255))


def chevron(size, direction, color, stroke_ratio=0.11):
    """V 形箭头，树的展开/折叠用。direction: "down" / "right"。"""
    k = size / 12.0
    if direction == "down":
        points = [(2.6 * k, 4.4 * k), (6.0 * k, 7.8 * k), (9.4 * k, 4.4 * k)]
    else:
        points = [(4.4 * k, 2.6 * k), (7.8 * k, 6.0 * k), (4.4 * k, 9.4 * k)]
    return Raster(size, size).fill(polyline(points, size * stroke_ratio), (*color, 255))


def magnifier(size, color, stroke_ratio=0.09):
    """放大镜图标（搜索框用）。"""
    r = Raster(size, size)
    k = size / 20.0
    w = size * stroke_ratio
    r.fill(polyline([(13.6 * k, 13.6 * k), (17.6 * k, 17.6 * k)], w), (*color, 255))
    r.fill(outline(circle(8.4 * k, 8.4 * k, 5.6 * k), w), (*color, 255))
    return r


def times(raster, factor):
    """最近邻放大，仅供调试时查看。"""
    w = raster.width * factor
    out = Raster(w, raster.height * factor)
    for y in range(raster.height):
        row = bytearray()
        for x in range(raster.width):
            i = (y * raster.width + x) * 4
            row += raster.px[i:i + 4] * factor
        for dy in range(factor):
            top = (y * factor + dy) * w * 4
            out.px[top:top + w * 4] = row
    return out
