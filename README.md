# 重复文件检查器 (DupChecker)

一个**纯本地、零依赖**的 Windows 重复文件查找工具。双击即用，不需要安装 Python，也不需要联网。

[![License](https://img.shields.io/badge/license-CC%20BY--SA%204.0-lightgrey.svg?logo=creativecommons&logoColor=white)](https://creativecommons.org/licenses/by-sa/4.0/)
[![Release](https://img.shields.io/github/v/release/ziyang89/dupchecker.svg)](https://github.com/ziyang89/dupchecker/releases)
[![Stars](https://img.shields.io/github/stars/ziyang89/dupchecker.svg)](https://github.com/ziyang89/dupchecker/stargazers)
[![Forks](https://img.shields.io/github/forks/ziyang89/dupchecker.svg)](https://github.com/ziyang89/dupchecker/forks)
[![Language](https://img.shields.io/badge/language-Python-blue.svg)](https://github.com/ziyang89/dupchecker)

![浅色主题](screenshot-light.png)

![深色主题](screenshot-dark.png)

## 功能

- **两种判重方式**：
  - **内容相同**：SHA-256 完全一致，逐字节确认过，删掉多余的副本不会丢数据。
  - **名称相似**：`photo.jpg` 与 `photo (1).jpg`、`方案.docx` 与 `方案_v2.docx` 这类名字相近的文件。只是「长得像」，内容不一定相同，所以**默认不勾选**，需要你自己确认。
- **不误判连号文件**：`IMG_0001.jpg … IMG_0500.jpg`、`track-01.mp3 …`、按日期编号的日志这类有规律的连号，不会被当成「名称相似」。
- **快**：只对「大小相同」的文件算哈希；先各读开头 64 KB 粗筛，开头一样的才整份读完。
- **原生桌面界面**（tkinter），仿 Windows 11 的观感，**跟随系统深色 / 浅色模式**，高 DPI 下不模糊。不依赖任何第三方库。
- **预览**：选中文件能直接看到图片缩略图（取自 Windows 资源管理器）、类型、修改时间、位置和哈希。
- **安全删除**：默认移入回收站，可恢复；「永久删除」需要两次确认，并且每次启动都回到关闭状态。
- **有依据的建议**：每组默认保留最早修改的那一个，其余预选；也可以改成保留最新的、文件名最短的或路径最短的。

## 和旧版本不一样的地方

- 连号文件（`IMG_0001…`、`track-01…`）不再被误判成重复。
- 「名称相似」的文件默认**不勾选**，只有内容完全相同的才预选。
- 默认包含子文件夹，默认跳过隐藏和系统文件。
- 「位置」一列显示相对于所检查文件夹的路径，不再是一长串完整路径。
- 记住上次的窗口位置和各项设置（「永久删除」除外）。

## 下载与使用

### 方式一：直接下载 exe

到 [Releases](https://github.com/ziyang89/dupchecker/releases/latest) 下载 `DupChecker.exe`，双击即可运行。

> 单文件、无需安装。首次启动因自解压会稍慢几秒。

### 方式二：源码运行

需要带 tkinter 的 Python（Windows 上官方安装包自带）：

```bash
python dupchecker_gui.py
```

## 使用说明

1. 选择要检查的文件夹（可以手动输入路径，或点「浏览…」），按回车或点「开始扫描」。
2. 扫描时进度条显示当前阶段、已读取的数据量、速度和预计剩余时间，随时可以停止。
3. 结果按组列出。点文件名前面的方框勾选要删除的文件，点组标题上的方框可以整组勾选或整组保留；前面的箭头用来折叠 / 展开这一组。
4. 选中一个文件，右侧会显示预览和详细信息，可以直接打开、在资源管理器中定位或复制路径。
5. 点「移入回收站 (N)」。删除前会列出清单让你确认；如果里面有名称相似的文件、或者某一组被整组删光，会用警告提醒你。

| 操作 | 说明 |
| --- | --- |
| `F5` / 路径框里按回车 | 重新扫描 |
| `Esc` / 「停止扫描」 | 停止扫描 |
| 方向键 + `空格` | 勾选 / 取消勾选当前行 |
| 回车 / 双击文件 | 用默认程序打开 |
| 双击组标题 | 折叠 / 展开 |
| 右键 | 打开、在资源管理器中显示、复制路径、勾选 / 取消勾选 |

**筛选和搜索**：「全部 / 内容相同 / 名称相似」按钮按类型筛选，搜索框按文件名或路径过滤。

**高级选项**（平时收起，点「高级选项 ▾」展开）：

- **忽略小于**：跳过太小的文件，下次扫描生效。
- **保留**：改变「每组保留哪一个」的建议。没被手动改动过的组会跟着变，你动过的组保持原样。
- **跳过隐藏和系统文件**：默认开启，`desktop.ini`、`Thumbs.db` 这类不参与比对。
- **主题**：跟随系统 / 浅色 / 深色。

设置保存在 `%LOCALAPPDATA%\DupChecker\settings.json`。程序出错时的详细信息写在同一个目录的 `%LOCALAPPDATA%\DupChecker\error.log`。

## 打包为独立 exe

```bash
pip install pyinstaller
python build_icon.py                       # 重新生成 appicon.ico（可选，需要 pip install pillow）
pyinstaller --noconfirm --distpath dist_gui --workpath build_gui 重复文件检查器.spec
python verify_icon.py                      # 启动 exe，检查窗口图标
```

产物位于 `dist_gui/重复文件检查器.exe`。

## 测试

`test_dupcore.py` 只用标准库，不需要 pytest：

```bash
python -m unittest test_dupcore
```

回收站相关的测试默认跳过（它会真的往回收站里放文件），需要时设置环境变量 `DUPCHECKER_TEST_TRASH=1` 再运行。

## 文件结构

| 文件 | 说明 |
| --- | --- |
| `dupchecker_gui.py` | 程序入口 |
| `dupcore.py` | 核心逻辑（扫描 / 判重 / 删除），不依赖界面，可以单独使用 |
| `dupui/__init__.py` | `dupui` 包的初始化文件 |
| `dupui/app.py` | 主窗口：布局、扫描和删除的流程、与用户的交互 |
| `dupui/theme.py` | 配色（浅色 / 深色）、字体和 ttk 样式 |
| `dupui/art.py` | 用代码画出界面用的小图（勾选框、开关、圆角等），输出 PNG |
| `dupui/widgets.py` | 自己拼的控件：圆角卡片、圆角输入框、进度条、滑块、细滚动条 |
| `dupui/preview.py` | 向 Windows 资源管理器要文件缩略图（后台线程） |
| `test_dupcore.py` | 核心逻辑的回归测试 |
| `build_icon.py` | 生成「双文档 + 放大镜」多尺寸图标 |
| `appicon.ico` / `appicon_master.png` | 软件图标 |
| `重复文件检查器.spec` | PyInstaller 打包配置 |
| `dist_gui/重复文件检查器.exe` | 打包好的单文件可执行程序 |
| `verify_icon.py` | 启动打包好的 exe，检查标题栏 / 任务栏图标 |
| `HANDOFF.md` | 交接文档：架构、算法要点、踩坑记录、发版流程（给维护者看） |

## 许可证

本项目采用 **CC BY-SA 4.0**（署名 - 相同方式共享 4.0 国际许可协议）。

使用本项目的任何人都必须：

- **署名**：注明原作者 ziyang89，并附上许可协议链接；
- **相同方式共享**：修改后的衍生作品必须以相同的 CC BY-SA 4.0 协议发布。

本项目**允许商业使用**（包括商业产品内嵌、售卖分发等），但须遵守上述署名与相同方式共享条件。

完整协议文本见 [LICENSE](LICENSE) 文件：[https://creativecommons.org/licenses/by-sa/4.0/](https://creativecommons.org/licenses/by-sa/4.0/)

## 支持作者

---

重复文件检查器由个人利用业余时间维护，完全免费、开源，不设会员、不卖功能、没有广告。如果它帮你省下了时间，欢迎微信扫码赞赏支持作者。

赞赏完全自愿，与软件功能、更新和任何服务无关；不赞赏也不影响正常使用。

<div align="center"><img src="sponsor.png" width="320" alt="赞赏码"></div>
