#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
dupcore 的回归测试（只用标准库）。

运行:  python -m unittest test_dupcore
"""

import ctypes
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import dupcore  # noqa: E402


def write(root, rel, data=b"x"):
    path = os.path.join(root, *rel.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
    return path


def names(group):
    return sorted(os.path.basename(f["path"]) for f in group["files"])


def scan(root, **kw):
    return dupcore.scan_folder(root, recursive=True, **kw)


def name_groups(root, **kw):
    res = scan(root, check_hash=False, **kw)
    return [names(g) for g in res["groups"]]


class TestNormalize(unittest.TestCase):
    def test_copy_markers(self):
        for variant in ("photo(1)", "photo （2）", "photo - 副本", "photo - 副本 (3)",
                        "photo_copy", "photo - Copy", "photo_复制", "Copy of photo",
                        "Copy (2) of photo"):
            self.assertEqual(dupcore.normalize_name(variant + ".jpg"), "photo", variant)

    def test_version_markers(self):
        for variant in ("方案", "方案_v2", "方案-final", "方案_final", "方案 new", "方案 v10 最终"):
            self.assertEqual(dupcore.normalize_name(variant + ".docx"), "方案", variant)

    def test_bare_numbers_are_kept(self):
        # 去掉裸编号会让所有相机照片变成同一个名字，所以必须保留
        self.assertEqual(dupcore.normalize_name("IMG_0001.jpg"), "img0001")
        self.assertEqual(dupcore.normalize_name("track-01.mp3"), "track01")
        self.assertEqual(dupcore.normalize_name("app-2024-01-05.log"), "app20240105")

    def test_words_inside_other_words_are_kept(self):
        self.assertEqual(dupcore.normalize_name("copyright.pdf"), "copyright")
        self.assertEqual(dupcore.normalize_name("newest.pdf"), "newest")
        self.assertEqual(dupcore.normalize_name("final exam.pdf"), "finalexam")
        self.assertEqual(dupcore.normalize_name("副本管理办法.docx"), "副本管理办法")

    def test_separators_ignored(self):
        self.assertEqual(dupcore.normalize_name("My File-name.txt"), "myfilename")

    def test_template(self):
        self.assertEqual(dupcore.name_template("IMG_0001.jpg"), "img#")
        self.assertEqual(dupcore.name_template("IMG-0002.JPG"), "img#")
        self.assertEqual(dupcore.name_template("photo.jpg"), "photo")


class TestHashGroups(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        self.addCleanup(self._tmp.cleanup)

    def test_identical_content_found_across_folders(self):
        blob = bytes(range(256)) * 40
        write(self.root, "a/data.bin", blob)
        write(self.root, "b/deep/copy_of_data.bin", blob)
        write(self.root, "c/other.bin", blob[:-1] + b"\x00")
        groups = scan(self.root)["groups"]
        self.assertEqual([names(g) for g in groups], [["copy_of_data.bin", "data.bin"]])
        self.assertEqual(groups[0]["reason"], "hash")
        self.assertEqual(groups[0]["waste"], len(blob))

    def test_same_size_different_content_not_grouped_even_with_same_head(self):
        # 大小、开头 64KB 都相同，只有结尾不同：必须读完整文件才能分辨
        head = bytes(range(256)) * 300
        write(self.root, "a/big.bin", head + b"AAAA")
        write(self.root, "b/big.bin", head + b"BBBB")
        write(self.root, "c/big.bin", head + b"AAAA")
        groups = scan(self.root, check_name=False)["groups"]
        self.assertEqual(len(groups), 1)
        self.assertEqual(names(groups[0]), ["big.bin", "big.bin"])
        self.assertEqual(sorted(os.path.dirname(f["path"]) for f in groups[0]["files"]),
                         [os.path.join(self.root, "a"), os.path.join(self.root, "c")])

    def test_small_files_and_zero_bytes(self):
        write(self.root, "a/empty.txt", b"")
        write(self.root, "b/empty.txt", b"")
        write(self.root, "a/tiny.txt", b"ab")
        write(self.root, "b/tiny.txt", b"ab")
        groups = scan(self.root, check_name=False)["groups"]
        self.assertEqual([names(g) for g in groups], [["tiny.txt", "tiny.txt"]])

    def test_min_size(self):
        write(self.root, "a/small.bin", b"12345")
        write(self.root, "b/small.bin", b"12345")
        res = scan(self.root, check_name=False, min_size=10)
        self.assertEqual(res["groups"], [])
        self.assertEqual(res["total_files"], 0)

    def test_keeper_is_oldest(self):
        blob = b"same content"
        old = write(self.root, "z/old.bin", blob)
        new = write(self.root, "a/new.bin", blob)
        os.utime(old, (1_000_000, 1_000_000))
        os.utime(new, (2_000_000, 2_000_000))
        group = scan(self.root, check_name=False)["groups"][0]
        self.assertEqual(group["files"][0]["path"], old)

    def test_unreadable_file_skipped(self):
        write(self.root, "a/locked.bin", b"1234567890")
        write(self.root, "b/locked.bin", b"1234567890")
        # 独占打开其中一个，模拟「文件被占用」
        path = os.path.join(self.root, "b", "locked.bin")
        handle = ctypes.windll.kernel32.CreateFileW(
            path, 0x80000000, 0, None, 3, 0x80, None)
        try:
            res = scan(self.root, check_name=False)
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
        self.assertEqual(res["groups"], [])
        self.assertEqual(res["unreadable"], 1)


class TestNameGroups(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        self.addCleanup(self._tmp.cleanup)
        self.n = 0

    def put(self, rel):
        """每个文件内容都不同：这里只测文件名判定。"""
        self.n += 1
        return write(self.root, rel, ("content %d " % self.n).encode() * (5 + self.n))

    def test_copies_with_markers(self):
        for rel in ("photo.jpg", "照片/photo(1).jpg", "备份/photo - 副本.jpg", "x/photo (2).jpg"):
            self.put(rel)
        self.assertEqual(name_groups(self.root), [
            ["photo (2).jpg", "photo - 副本.jpg", "photo(1).jpg", "photo.jpg"]])

    def test_copy_marker_after_number(self):
        # Windows 连续复制会产生「xx - 副本 (3)」这种「标记 + 编号」叠加的名字
        for rel in ("scan.pdf", "scan - 副本 (3).pdf", "scan(2).pdf", "scan copy.pdf"):
            self.put(rel)
        self.assertEqual(name_groups(self.root),
                         [["scan - 副本 (3).pdf", "scan copy.pdf", "scan(2).pdf", "scan.pdf"]])

    def test_versions_of_a_document(self):
        for rel in ("方案.docx", "方案_v2.docx", "方案_final.docx", "方案_new.docx"):
            self.put(rel)
        self.assertEqual(name_groups(self.root), [
            ["方案.docx", "方案_final.docx", "方案_new.docx", "方案_v2.docx"]])

    def test_camera_numbering_is_not_a_duplicate(self):
        for i in range(1, 13):
            self.put("IMG_%04d.jpg" % i)
        self.assertEqual(name_groups(self.root), [])

    def test_counter_reset_in_another_folder(self):
        # 两个活动各自从 IMG_0001 开始编号，是不同的照片
        for i in range(1, 6):
            self.put("2023/IMG_%04d.jpg" % i)
            self.put("2024/IMG_%04d.jpg" % i)
        self.assertEqual(name_groups(self.root), [])

    def test_copy_of_a_numbered_file_still_found(self):
        for i in range(1, 5):
            self.put("IMG_%04d.jpg" % i)
        self.put("IMG_0003 - 副本.jpg")
        self.assertEqual(name_groups(self.root), [["IMG_0003 - 副本.jpg", "IMG_0003.jpg"]])

    def test_tracks_and_dated_logs(self):
        for i in range(1, 7):
            self.put("track-%02d.mp3" % i)
            self.put("logs/app-2024-01-%02d.log" % i)
            self.put("shots/截图 2024-01-%02d 1015%02d.png" % (i, i))
        self.assertEqual(name_groups(self.root), [])

    def test_different_extensions_are_never_compared(self):
        for i in (501, 502):
            self.put("IMG_%04d.CR2" % i)
            self.put("IMG_%04d.JPG" % i)
        self.put("报告.docx")
        self.put("报告.pdf")
        self.assertEqual(name_groups(self.root), [])

    def test_gallery_download_with_parenthesised_numbers(self):
        # image(1)…image(30)：几十个连号的图，各不相同
        for i in range(1, 31):
            self.put("image (%d).jpg" % i)
        self.put("image.jpg")
        self.assertEqual(name_groups(self.root), [])

    def test_same_name_in_many_folders_is_not_reported(self):
        # 每个项目目录都有自己的 config.json，内容各不相同
        for i in range(12):
            self.put("proj%02d/config.json" % i)
        self.assertEqual(name_groups(self.root), [])

    def test_same_name_in_a_few_folders_is_reported(self):
        for i in range(3):
            self.put("proj%d/年度总结.pdf" % i)
        self.assertEqual(name_groups(self.root),
                         [["年度总结.pdf", "年度总结.pdf", "年度总结.pdf"]])

    def test_base_and_numbered_variants(self):
        for rel in ("report.docx", "report_1.docx", "report_2.docx", "预算(2025).xlsx", "预算.xlsx"):
            self.put(rel)
        self.assertEqual(name_groups(self.root),
                         [["report.docx", "report_1.docx", "report_2.docx"],
                          ["预算(2025).xlsx", "预算.xlsx"]])

    def test_similar_names_need_same_directory(self):
        self.put("a/第一季度报告.pdf")
        self.put("b/第一季度报告修改版.pdf")
        self.assertEqual(name_groups(self.root), [])

    def test_similar_names_in_same_directory(self):
        self.put("第一季度报告.pdf")
        self.put("第一季度报告_修改版.pdf")
        groups = name_groups(self.root)
        self.assertEqual(len(groups), 1)

    def test_threshold(self):
        self.put("abcdef.pdf")
        self.put("abcdefgh.pdf")      # 对 abcdef 相似度 6/7 ≈ 86%
        self.put("abcdwxyz.pdf")      # 对 abcdef 相似度 4/6 ≈ 67%
        self.assertEqual(name_groups(self.root, threshold=0.8),
                         [["abcdef.pdf", "abcdefgh.pdf"]])
        self.assertEqual(name_groups(self.root, threshold=0.9), [])

    def test_similarity_is_transitive(self):
        # 并查集会把 A~B、B~C 串成一组，即使 A 和 C 并不那么像
        self.put("abcdef.pdf")
        self.put("abcdefgh.pdf")      # 与 abcdef 相似度 ≈ 86%
        self.put("abcdefghijkl.pdf")  # 与 abcdefgh 相似度 8/10 = 80%
        self.assertEqual(len(name_groups(self.root, threshold=0.8)[0]), 3)

    def test_series_members_do_not_bridge_other_files(self):
        for i in range(1, 10):
            self.put("IMG_%04d.jpg" % i)
        self.put("report.docx")
        self.put("report_v2.docx")
        self.assertEqual(name_groups(self.root), [["report.docx", "report_v2.docx"]])

    def test_hash_group_not_repeated_as_name_group(self):
        blob = b"identical"
        write(self.root, "a/年度总结.pdf", blob)
        write(self.root, "b/年度总结.pdf", blob)
        res = scan(self.root)
        self.assertEqual([(g["reason"], len(g["files"])) for g in res["groups"]], [("hash", 2)])


class TestSystemFiles(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        self.addCleanup(self._tmp.cleanup)

    def hide(self, rel):
        path = write(self.root, rel, b"same")
        self.set_hidden(path)
        return path

    def set_hidden(self, path):
        ctypes.windll.kernel32.SetFileAttributesW(path, 0x2 | 0x4)   # HIDDEN | SYSTEM

    def test_hidden_and_system_files_skipped(self):
        self.hide("a/desktop.ini")
        self.hide("b/desktop.ini")
        write(self.root, "a/normal.txt", b"same")
        write(self.root, "b/normal.txt", b"same")
        res = scan(self.root, skip_system=True)
        self.assertEqual([names(g) for g in res["groups"]], [["normal.txt", "normal.txt"]])
        self.assertEqual(res["total_files"], 2)

    def test_hidden_files_kept_when_not_skipping(self):
        self.hide("a/desktop.ini")
        self.hide("b/desktop.ini")
        res = scan(self.root, skip_system=False, check_name=False)
        self.assertEqual([names(g) for g in res["groups"]], [["desktop.ini", "desktop.ini"]])

    def test_hidden_directory_skipped(self):
        write(self.root, "a/normal.txt", b"same")
        write(self.root, "secret/inside.txt", b"same")
        self.set_hidden(os.path.join(self.root, "secret"))
        res = scan(self.root, skip_system=True)
        self.assertEqual(res["total_files"], 1)

    def test_hidden_directory_kept_when_not_skipping(self):
        write(self.root, "a/normal.txt", b"same")
        write(self.root, "secret/inside.txt", b"same")
        self.set_hidden(os.path.join(self.root, "secret"))
        res = scan(self.root, skip_system=False)
        self.assertEqual(res["total_files"], 2)

    def test_recycle_bin_folder_never_scanned(self):
        write(self.root, "$RECYCLE.BIN/S-1-5-21/old.txt", b"same")
        write(self.root, "new.txt", b"same")
        res = scan(self.root, check_name=False)
        self.assertEqual(res["total_files"], 1)

    def test_not_recursive(self):
        write(self.root, "a.txt", b"same")
        write(self.root, "sub/b.txt", b"same")
        res = dupcore.scan_folder(self.root, recursive=False, check_name=False)
        self.assertEqual(res["total_files"], 1)


class TestProgressAndCancel(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        self.addCleanup(self._tmp.cleanup)

    def test_stages_and_byte_progress(self):
        blob = bytes(range(256)) * 8192            # 2 MB
        write(self.root, "a/big.bin", blob)
        write(self.root, "b/big.bin", blob)
        events = []

        def progress(stage, done, total, cur):
            events.append((stage, done, total))

        scan(self.root, progress=progress)
        stages = [e[0] for e in events]
        self.assertEqual(stages[0], "collect")
        self.assertEqual(stages[-1], "done")
        # 进度按字节计。粗筛只读开头（每个文件至多 64 KB），精读才读整份；
        # 两个阶段的分母都正好是这一步要读的量，最后都读到 100%
        for stage, total in (("hash", 2 * dupcore.PARTIAL_BYTES), ("verify", 2 * len(blob))):
            events_of = [e for e in events if e[0] == stage]
            self.assertTrue(events_of, stage)
            self.assertTrue(all(e[2] == total for e in events_of), stage)
            self.assertEqual([e[1] for e in events_of], sorted(e[1] for e in events_of), stage)
            self.assertEqual(events_of[-1][1], total, stage)

    def test_verify_only_counts_files_that_need_a_full_read(self):
        # 同样大小的四个文件：a、b、c 开头相同，d 开头就不同。
        # 精读的分母只算 a、b、c；b 和 a 只是开头相同，不能被算成重复
        head = bytes(range(256)) * 256                # 64 KB
        write(self.root, "a.bin", head + b"a" * 65536)
        write(self.root, "b.bin", head + b"b" * 65536)
        write(self.root, "c.bin", head + b"a" * 65536)
        write(self.root, "d.bin", b"\xff" * 131072)
        events = []
        scan(self.root, progress=lambda stage, done, total, cur: events.append((stage, total)))
        self.assertEqual({total for stage, total in events if stage == "verify"}, {3 * 131072})
        self.assertEqual([names(g) for g in scan(self.root)["groups"]], [["a.bin", "c.bin"]])

    def test_cancel_during_hash_of_a_huge_file(self):
        # 旧版只在「整个文件读完」后才检查取消，大文件会卡很久
        big = os.path.join(self.root, "a", "big.bin")
        os.makedirs(os.path.dirname(big))
        with open(big, "wb") as f:
            f.truncate(600 * 1024 * 1024)           # 稀疏式的空文件，不占磁盘
        write(self.root, "b/big.bin", b"")
        with open(os.path.join(self.root, "b", "big.bin"), "wb") as f:
            f.truncate(600 * 1024 * 1024)
        calls = [0]

        def cancel():
            calls[0] += 1
            return calls[0] > 5

        t0 = time.time()
        with self.assertRaises(dupcore.ScanCancelled):
            scan(self.root, check_name=False, cancel=cancel)
        self.assertLess(time.time() - t0, 5)

    def test_cancel_before_hash(self):
        write(self.root, "a.bin", b"same")
        write(self.root, "b.bin", b"same")
        with self.assertRaises(dupcore.ScanCancelled):
            scan(self.root, cancel=lambda: True)

    def test_missing_folder(self):
        with self.assertRaises(ValueError):
            scan(os.path.join(self.root, "nope"))


class TestDelete(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        self.addCleanup(self._tmp.cleanup)

    def paths(self, n):
        return [write(self.root, "f%02d.txt" % i, b"data") for i in range(n)]

    def test_permanent_delete(self):
        paths = self.paths(5)
        seen = []
        res = dupcore.delete_files(paths + [os.path.join(self.root, "gone.txt")],
                                   to_trash=False, progress=lambda d, t, p: seen.append(d))
        self.assertEqual(sorted(res["deleted"]), sorted(paths))
        self.assertEqual(len(res["failed"]), 1)
        self.assertFalse(any(os.path.exists(p) for p in paths))
        self.assertEqual(seen[-1], 6)

    def test_permanent_delete_readonly_file(self):
        path = write(self.root, "readonly.txt", b"data")
        os.chmod(path, 0o444)
        res = dupcore.delete_files([path], to_trash=False)
        self.assertEqual(res["deleted"], [path])
        self.assertFalse(os.path.exists(path))

    def test_empty_list(self):
        self.assertEqual(dupcore.delete_files([], to_trash=False),
                         {"deleted": [], "failed": {}, "cancelled": False})


@unittest.skipUnless(os.environ.get("DUPCHECKER_TEST_TRASH"),
                     "会往回收站里放测试文件；设置 DUPCHECKER_TEST_TRASH=1 后才运行")
class TestRecycle(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        self.addCleanup(self._tmp.cleanup)

    def test_batch_recycle(self):
        paths = [write(self.root, "trash%02d.txt" % i, b"to be recycled") for i in range(8)]
        missing = os.path.join(self.root, "missing.txt")
        # 混进一个不存在的路径：它应当被标成「已不存在」，其余照常进回收站
        res = dupcore.delete_files(paths + [missing], to_trash=True)
        self.assertEqual(sorted(res["deleted"]), sorted(paths))
        self.assertEqual(list(res["failed"]), [missing])
        self.assertFalse(any(os.path.exists(p) for p in paths))
        self.assertFalse(res["cancelled"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
