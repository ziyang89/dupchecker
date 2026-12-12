#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
重复文件检查器 - 核心逻辑（无界面）
==================================
职责：扫描文件夹、判定重复、删除文件。与界面完全解耦，便于测试。

判定重复的两种方式（满足任一即视为重复）:
  1. 哈希相同   : 文件内容完全一致（SHA-256）。
  2. 文件名相似 : 同扩展名下，归一化后相同（如 photo.jpg 与 photo(1).jpg），
                 或同目录内模糊相似度达到阈值（如 report.pdf 与 report_v2.pdf）。

文件名判重有两道保险，避免把不相干的文件成组误报:
  - 只在同扩展名之间比较。IMG_0421.JPG 与 IMG_0421.CR2 是同一张照片的两种格式，不是重复。
  - 排除「连号系列」。IMG_0001.jpg 与 IMG_0002.jpg、track-01.mp3 与 track-02.mp3 只是
    编号相邻的不同文件；归一化后同名的文件一旦过多（几十个 config.json、cover.jpg），
    也视为各目录自带的同类资源而不报告。

性能优化：只对「大小相同」的文件计算哈希——大小不同的文件内容必然不同，
无需读盘；大小相同的再先比开头 64KB，只有开头也一致的才读完整文件。
"""

import difflib
import hashlib
import os
import re
import time

__all__ = [
    "compute_hash", "normalize_name", "human_size", "scan_folder",
    "recycle_one", "delete_files", "ScanCancelled",
]

# 归一化后同名（或同一连号模板）的文件超过这个数，就当作系列文件/同类资源，不做名称匹配
SERIES_LIMIT = 8
# 同目录同扩展名的文件超过这个数时跳过模糊匹配，避免 O(n^2) 拖慢扫描
FUZZY_BUCKET_LIMIT = 400
# 粗筛时只读文件开头这么多字节
PARTIAL_BYTES = 64 * 1024
# 递归扫描时永远不进入的系统目录
EXCLUDE_DIRS = {"$recycle.bin", "system volume information"}

_FILE_HIDDEN = 0x2
_FILE_SYSTEM = 0x4
_FILE_OFFLINE = 0x1000
_FILE_RECALL_ON_OPEN = 0x40000
_FILE_RECALL_ON_DATA_ACCESS = 0x400000
# 仅在线的云盘文件（OneDrive「按需文件」等）：一读就会触发下载，所以不比对内容
_FILE_CLOUD_ONLY = _FILE_OFFLINE | _FILE_RECALL_ON_OPEN | _FILE_RECALL_ON_DATA_ACCESS


class ScanCancelled(Exception):
    """扫描被用户取消。"""
    pass


def human_size(n):
    """把字节数转成易读字符串。"""
    if n is None or n < 0:
        return "-"
    units = ["B", "KB", "MB", "GB", "TB"]
    i = 0
    f = float(n)
    while f >= 1024 and i < len(units) - 1:
        f /= 1024.0
        i += 1
    if i == 0:
        return "%d B" % n
    return "%.1f %s" % (f, units[i])


def compute_hash(path, algo="sha256", chunk=1024 * 1024, limit=None, on_chunk=None):
    """分块计算文件哈希，避免大文件占满内存。

    limit     : 最多读入这么多字节（粗筛用），None 表示读完整文件
    on_chunk  : 每读完一块回调一次 on_chunk(nbytes)，可用来报进度/请求取消
                （回调里抛出 ScanCancelled 即中止）
    """
    h = hashlib.new(algo)
    remaining = limit
    with open(path, "rb") as f:
        while True:
            n = chunk if remaining is None else min(chunk, remaining)
            b = f.read(n)
            if not b:
                break
            h.update(b)
            if on_chunk:
                on_chunk(len(b))
            if remaining is not None:
                remaining -= len(b)
                if remaining <= 0:
                    break
    return h.hexdigest()


_RE_NUM_SUFFIX = re.compile(r"[\(\（\[【]\s*\d+\s*[\)\）\]】]")
_RE_VERSION = re.compile(r"(?<![a-z0-9])v\d+(?![a-z0-9])")
_RE_COPY_HEAD = re.compile(r"^copy\s+of\s+")
# 副本/版本标记只从末尾去掉。英文词要求左右不紧挨字母数字：
# report_final、report-final、方案copy 都算标记，copyright / newest 不受影响。
_RE_COPY_TAIL = re.compile(
    r"(?:[\s\-_]*(?<![a-z0-9])(?:copy|final|new)"
    r"|[\s\-_]*(?:副本|複本|复制|複製|拷贝|拷貝|最终|最終))$")
_RE_SEP = re.compile(r"[\s\-_\.]+")
_RE_DIGITS = re.compile(r"\d+")


def normalize_name(filename):
    """把文件名归一化，去掉副本标记/编号，用于「文件名相似」判定。

    末尾的 (1)、(2)、- 副本、_copy、_v2、_final 等都视为同一份文件的副本/版本：
    photo.jpg、photo(1).jpg、photo - 副本.jpg 归一化后都是 photo。
    不去掉 _1、-1 这类裸编号：IMG_0001、track-01 去掉后所有照片/曲目都会变成同一个名字。
    """
    name = os.path.splitext(filename)[0].lower()
    while True:
        new = _RE_NUM_SUFFIX.sub("", name)
        new = _RE_VERSION.sub("", new)
        new = _RE_COPY_TAIL.sub("", new)
        new = _RE_COPY_HEAD.sub("", new).strip()
        if new == name:
            break
        name = new
    return _RE_SEP.sub("", name)


def name_template(filename):
    """连号模板：把归一化名里的数字串换成 #。

    IMG_0001、IMG_0002、IMG_0003 - 副本 的模板都是 img#：
    它们是连号系列里的不同文件，彼此不算重复。
    """
    return _RE_DIGITS.sub("#", normalize_name(filename))


# ----------------------------------------------------------------------------
# 扫描
# ----------------------------------------------------------------------------
def _is_link(entry):
    """符号链接或目录联接（NTFS junction）——不跟随，也不当作普通文件处理。"""
    is_junction = getattr(entry, "is_junction", None)
    return entry.is_symlink() or (is_junction is not None and is_junction())


def _walk_files(top, recursive, skip_system):
    """生成 (路径, stat) 。读不了的条目直接跳过，不中断整个扫描。"""
    try:
        it = os.scandir(top)
    except OSError:
        return
    with it:
        for entry in it:
            try:
                if _is_link(entry):
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if not recursive or entry.name.lower() in EXCLUDE_DIRS:
                        continue
                    st = entry.stat(follow_symlinks=False)
                    attrs = getattr(st, "st_file_attributes", 0)
                    if skip_system and attrs & (_FILE_HIDDEN | _FILE_SYSTEM):
                        continue
                    for item in _walk_files(entry.path, recursive, skip_system):
                        yield item
                    continue
                if not entry.is_file(follow_symlinks=False):
                    continue
                # Windows 上这次 stat 用的是 scandir 已经拿到的数据，不再产生系统调用
                yield entry.path, entry.stat(follow_symlinks=False)
            except OSError:
                continue


def _mark_series(records):
    """给记录打上 r["series"]：同名的太多，或属于一个很大的连号模板。

    打上标记的文件不参与名称匹配——它们要么是编号不同的独立文件，
    要么是每个目录各自一份的同类资源（config.json、cover.jpg）。
    """
    by_norm, by_tmpl = {}, {}
    for r in records:
        norm_key = (r["norm"], r["ext"])
        by_norm[norm_key] = by_norm.get(norm_key, 0) + 1
        if "#" in r["tmpl"]:
            tmpl_key = (r["tmpl"], r["ext"])
            by_tmpl[tmpl_key] = by_tmpl.get(tmpl_key, 0) + 1
    for r in records:
        r["series"] = (by_norm[(r["norm"], r["ext"])] > SERIES_LIMIT
                       or by_tmpl.get((r["tmpl"], r["ext"]), 0) > SERIES_LIMIT)


def _cluster_by_name(records, threshold):
    """用并查集把「文件名相同/相似」的记录聚成簇。返回簇列表（每簇是下标列表）。

    records 需要是归一化名非空、且不属于连号系列的文件。
    """
    parent = list(range(len(records)))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    # 1) 归一化后完全相同的直接归为一簇（限同扩展名）
    by_norm = {}
    for i, r in enumerate(records):
        by_norm.setdefault((r["norm"], r["ext"]), []).append(i)
    for idxs in by_norm.values():
        for k in idxs[1:]:
            union(idxs[0], k)

    # 2) 同目录 + 同扩展名内做模糊匹配（限制规模，避免全量 O(n^2) 爆炸）
    by_de = {}
    for i, r in enumerate(records):
        by_de.setdefault((os.path.dirname(r["path"]), r["ext"]), []).append(i)

    for idxs in by_de.values():
        n = len(idxs)
        if n < 2 or n > FUZZY_BUCKET_LIMIT:      # 超大目录跳过模糊匹配，避免卡死
            continue
        for i in range(n):
            a = records[idxs[i]]
            for j in range(i + 1, n):
                b = records[idxs[j]]
                if a["tmpl"] == b["tmpl"]:
                    # 只差一串数字：IMG_0001 / IMG_0002、2024-01-01 / 2024-01-02
                    # 是编号相邻的不同文件，不是重复
                    continue
                # 剪枝：SequenceMatcher.ratio() 的数学上界是 2*min/(la+lb)，
                # 上界都够不到阈值就不必做昂贵的相似度计算。
                la, lb = len(a["norm"]), len(b["norm"])
                if 2.0 * min(la, lb) / (la + lb) < threshold:
                    continue
                if difflib.SequenceMatcher(None, a["norm"], b["norm"],
                                           autojunk=False).ratio() >= threshold:
                    union(idxs[i], idxs[j])

    clusters = {}
    for i in range(len(records)):
        clusters.setdefault(find(i), []).append(i)
    return [sorted(c) for c in clusters.values() if len(c) > 1]


def scan_folder(folder, recursive=False, check_hash=True, check_name=True,
                threshold=0.8, min_size=0, skip_system=False,
                progress=None, cancel=None):
    """
    扫描文件夹并返回重复分组。

    参数:
        folder     : 目标文件夹
        recursive  : 是否递归子目录
        check_hash : 是否按内容（哈希）判重
        check_name : 是否按文件名相似判重
        threshold  : 文件名相似度阈值 0~1
        min_size   : 忽略小于该字节数的文件
        skip_system: 跳过隐藏/系统属性的文件和目录（desktop.ini、Thumbs.db、AppData 之类）
        progress   : 回调 progress(stage, done, total, current_path)
        cancel     : 可调用对象，返回 True 表示请求取消

    progress 的各阶段:
        "collect"  done=已发现的文件数, total=0
        "hash"     粗筛：done=已读字节数, total=候选文件开头部分（各至多 64 KB）之和
        "verify"   精读：done=已读字节数, total=需要整份读完的文件的总大小
        "name"     文件名比对开始/结束
        "done"     扫描结束
        两个内容比对阶段的分母都是这一步真正要读的量，所以进度条都能走到 100%。

    返回: {"groups": [...], "total_files": n, "unreadable": n, "cloud_only": n}
        每个 group: {"reason": "hash"/"name", "detail": str, "files": [rec...], "waste": 字节}
        每个 rec  : {"path","name","size","mtime","hash","norm","tmpl","ext","series"}
    """
    def _tick(stage, done, total, cur=""):
        if progress:
            progress(stage, done, total, cur)

    def _check_cancel():
        if cancel and cancel():
            raise ScanCancelled()

    if not os.path.isdir(folder):
        raise ValueError("文件夹不存在或无法访问：\n" + str(folder))
    folder = os.path.abspath(folder)      # 结果里一律用绝对路径

    # ---- 阶段 1: 收集文件 ----
    _tick("collect", 0, 0, folder)
    records = []
    unreadable = 0
    cloud_only = 0
    for path, st in _walk_files(folder, recursive, skip_system):
        _check_cancel()
        attrs = getattr(st, "st_file_attributes", 0)
        if skip_system and attrs & (_FILE_HIDDEN | _FILE_SYSTEM):
            continue
        if st.st_size < min_size:
            continue
        if attrs & _FILE_CLOUD_ONLY:
            cloud_only += 1
        name = os.path.basename(path)
        norm = normalize_name(name)
        records.append({
            "path": path,
            "name": name,
            "size": st.st_size,
            "mtime": st.st_mtime,
            "hash": None,
            "norm": norm,
            "tmpl": _RE_DIGITS.sub("#", norm),
            "ext": os.path.splitext(path)[1].lower(),
            "series": False,
            "cloud": bool(attrs & _FILE_CLOUD_ONLY),
        })
        _tick("collect", len(records), 0, path)

    total = len(records)
    groups = []
    hash_group_of = {}          # id(rec) -> 哈希组下标

    # ---- 阶段 2: 内容判重（仅对大小相同的文件计算哈希）----
    if check_hash and total > 1:
        by_size = {}
        for r in records:
            by_size.setdefault(r["size"], []).append(r)
        # 0 字节文件全部"内容相同"但删了不省空间，只会产生噪音分组，跳过
        candidates = [r for rs in by_size.values()
                      if len(rs) > 1 and rs[0]["size"] > 0 for r in rs]
        candidates = [r for r in candidates if not r["cloud"]]
        done = [0]
        state = {"path": "", "tick": 0.0, "stage": "hash",
                 "total": sum(min(r["size"], PARTIAL_BYTES) for r in candidates)}

        def on_chunk(nbytes):
            # 每读一块都有机会报进度和取消，几十 GB 的大文件也不会让界面卡住
            done[0] += nbytes
            _check_cancel()
            now = time.monotonic()
            if now - state["tick"] > 0.05:
                state["tick"] = now
                _tick(state["stage"], done[0], state["total"], state["path"])

        _tick("hash", 0, state["total"], "")

        # 粗筛：先只读开头。大小相同但开头就不一样的文件，没必要整份读完
        by_partial = {}
        for r in candidates:
            _check_cancel()
            state["path"] = r["path"]
            whole = r["size"] <= PARTIAL_BYTES
            try:
                digest = compute_hash(r["path"], on_chunk=on_chunk,
                                      limit=None if whole else PARTIAL_BYTES)
            except OSError:
                unreadable += 1
                continue
            if whole:
                r["hash"] = digest          # 小文件读完开头就是读完了
            else:
                by_partial.setdefault((r["size"], digest), []).append(r)
            _tick("hash", done[0], state["total"], r["path"])

        # 精读：开头一致的才读完整文件。这一步的分母只算这些文件，
        # 否则进度条会一直停在很小的百分比上，然后突然跳到头
        pending = [r for rs in by_partial.values() if len(rs) > 1 for r in rs]
        done[0] = 0
        state["stage"], state["total"] = "verify", sum(r["size"] for r in pending)
        if pending:
            _tick("verify", 0, state["total"], "")
        for r in pending:
            _check_cancel()
            state["path"] = r["path"]
            try:
                r["hash"] = compute_hash(r["path"], on_chunk=on_chunk)
            except OSError:
                unreadable += 1
            _tick("verify", done[0], state["total"], r["path"])

        by_hash = {}
        for r in candidates:
            if r["hash"]:
                by_hash.setdefault(r["hash"], []).append(r)
        for rs in by_hash.values():
            if len(rs) > 1:
                rs = sorted(rs, key=lambda x: (x["mtime"], len(x["path"]), x["path"]))
                waste = rs[0]["size"] * (len(rs) - 1)
                hash_group_of.update((id(r), len(groups)) for r in rs)
                groups.append({
                    "reason": "hash",
                    "detail": "内容完全相同（SHA-256 一致）· 可释放 %s" % human_size(waste),
                    "files": rs,
                    "waste": waste,
                })

    # ---- 阶段 3: 文件名判重 ----
    if check_name and total > 1:
        _tick("name", 0, total, "")
        _check_cancel()
        usable = [r for r in records if r["norm"]]
        _mark_series(usable)
        usable = [r for r in usable if not r["series"]]
        clusters = _cluster_by_name(usable, threshold)
        for c in clusters:
            _check_cancel()
            files = [usable[i] for i in c]      # 下标是相对 usable 的
            # 整簇都已列在同一个哈希组里的话，不再重复列出
            owners = {hash_group_of.get(id(f), -1) for f in files}
            if len(owners) == 1 and -1 not in owners:
                continue
            files = sorted(files, key=lambda x: (x["mtime"], len(x["path"]), x["path"]))
            waste = sum(f["size"] for f in files[1:])
            groups.append({
                "reason": "name",
                "detail": "文件名高度相似（≥ %.0f%%）· 内容未必相同" % (threshold * 100),
                "files": files,
                "waste": waste,
            })
        _tick("name", total, total, "")

    # 哈希组排在前面（更可靠），组内按可释放空间降序
    groups.sort(key=lambda g: (0 if g["reason"] == "hash" else 1, -g.get("waste", 0)))
    _tick("done", total, total, "")
    return {"groups": groups, "total_files": total,
            "unreadable": unreadable, "cloud_only": cloud_only}


# ----------------------------------------------------------------------------
# 删除（送回收站 / 永久删除）
# ----------------------------------------------------------------------------
def _file_op_struct():
    import ctypes
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        # 注意：必须用默认（自然）对齐。实测 64 位下按 1 字节对齐传参会导致访问冲突。
        _fields_ = [
            ("hwnd", wintypes.HWND),
            ("wFunc", wintypes.UINT),
            ("pFrom", wintypes.LPCWSTR),
            ("pTo", wintypes.LPCWSTR),
            ("fFlags", ctypes.c_uint16),
            ("fAnyOperationsAborted", wintypes.BOOL),
            ("hNameMappings", ctypes.c_void_p),
            ("lpszProgressTitle", wintypes.LPCWSTR),
        ]

    return SHFILEOPSTRUCTW


def _recycle(paths, hwnd=None):
    """把一批路径交给资源管理器删除（进回收站）。返回 (返回码, 是否被用户中止)。"""
    import ctypes

    FO_DELETE = 3
    FOF_SILENT = 0x0004
    FOF_NOCONFIRMATION = 0x0010
    FOF_ALLOWUNDO = 0x0040
    FOF_NOERRORUI = 0x0400
    FOF_WANTNUKEWARNING = 0x4000

    src = "".join(os.path.abspath(p) + "\0" for p in paths) + "\0"
    op = _file_op_struct()(
        hwnd, FO_DELETE, src, None,
        FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_NOERRORUI | FOF_SILENT
        | FOF_WANTNUKEWARNING,      # 位置不支持回收站时弹系统确认框，而不是悄悄永久删除
        False, None, None,
    )
    code = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    return code, bool(op.fAnyOperationsAborted)


def recycle_one(path, hwnd=None):
    """送 Windows 回收站，成功返回 True。"""
    try:
        code, aborted = _recycle([path], hwnd)
        return code == 0 and not aborted
    except Exception:
        return False


def _remove_forever(path):
    """永久删除单个文件；成功返回 None，失败返回原因。"""
    try:
        os.remove(path)
    except PermissionError:
        # 只读文件：去掉只读属性再试一次
        try:
            os.chmod(path, 0o666)
            os.remove(path)
        except OSError as e:
            return str(e)
    except OSError as e:
        return str(e)
    return None


def _try_recycle(paths, hwnd):
    """_recycle 的安全包装：任何异常都当作失败处理。"""
    try:
        return _recycle(paths, hwnd)
    except Exception:
        return -1, False


def delete_files(paths, to_trash=True, progress=None, hwnd=None):
    """
    批量删除。to_trash=True 送回收站（可恢复），False 为永久删除。
    返回 {"deleted": [...], "failed": {path: reason}, "cancelled": bool}

    送回收站时整批交给系统处理（一次调用，比逐个快得多）；
    整批没有成功时再逐个重试，弄清每个文件各自的结果。
    progress(done, total, path) 每处理完一个文件回调一次。
    """
    deleted, failed = [], {}
    state = {"done": 0, "cancelled": False}
    total = len(paths)

    def _step(path):
        state["done"] += 1
        if progress:
            progress(state["done"], total, path)

    def _ok(path):
        deleted.append(path)
        _step(path)

    def _fail(path, reason):
        failed[path] = reason
        _step(path)

    def _one(path, hwnd_):
        """单个文件送回收站；返回 True 表示成功，False 表示失败，None 表示用户中止。"""
        code, aborted = _try_recycle([path], hwnd_)
        if code == 0 and not aborted:
            return True
        if aborted:
            state["cancelled"] = True
            return None
        # 有些情况下返回码非 0 但文件其实已经删掉了
        return not os.path.exists(path)

    paths = list(paths)
    todo = []
    for p in paths:                  # 先摘掉已经不存在的，后面「文件不在了」才等于「删掉了」
        if os.path.exists(p):
            todo.append(p)
        else:
            _fail(p, "文件已不存在")

    if not to_trash:
        for p in todo:
            reason = _remove_forever(p)
            _fail(p, reason) if reason else _ok(p)
        return {"deleted": deleted, "failed": failed, "cancelled": False}

    for i in range(0, len(todo), 500):
        batch = todo[i:i + 500]
        if not state["cancelled"]:
            code, aborted = _try_recycle(batch, hwnd)
            if code == 0 and not aborted:
                for p in batch:
                    _ok(p)
                continue
            state["cancelled"] = aborted
        # 整批没成功（或者已被用户中止）：逐个核对结果
        for p in batch:
            if not os.path.exists(p):
                _ok(p)                      # 出错/中止之前就已经删掉的
            elif state["cancelled"]:
                _fail(p, "已取消")          # 不再重试，免得确认框弹个没完
            elif _one(p, hwnd):
                _ok(p)
            elif state["cancelled"]:
                _fail(p, "已取消")
            else:
                _fail(p, "无法送入回收站（权限不足、文件被占用，或该位置不支持回收站）")
    return {"deleted": deleted, "failed": failed, "cancelled": state["cancelled"]}
