#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
重复文件检查器 - 原生桌面版
===========================
纯 Python 标准库（tkinter）实现的独立窗口程序，不需要浏览器、不需要联网、
不依赖任何第三方库。

用法:  python dupchecker_gui.py
打包:  pyinstaller --distpath dist_gui --workpath build_gui --noconfirm 重复文件检查器.spec
"""

from dupui.app import App


def main():
    App().run()


if __name__ == "__main__":
    main()
