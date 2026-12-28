# 重复文件检查器 (DupChecker)

一个**纯本地、不联网**的 Windows 重复文件查找工具。核心用 **Rust** 编写，界面是 **Arke 风格**（亚克力窗口透出桌面壁纸的磨砂感 + 中性纸面 + 橙色主色）的桌面窗口（Tauri 2 + 原生 HTML/CSS/JS），双击即用。

[![License](https://img.shields.io/badge/license-CC%20BY--SA%204.0-lightgrey.svg?logo=creativecommons&logoColor=white)](https://creativecommons.org/licenses/by-sa/4.0/)
[![Release](https://img.shields.io/github/v/release/ziyang89/dupchecker.svg)](https://github.com/ziyang89/dupchecker/releases)
[![Stars](https://img.shields.io/github/stars/ziyang89/dupchecker.svg)](https://github.com/ziyang89/dupchecker/stargazers)
[![Forks](https://img.shields.io/github/forks/ziyang89/dupchecker.svg)](https://github.com/ziyang89/dupchecker/forks)
[![Language](https://img.shields.io/badge/core-Rust-orange.svg)](https://github.com/ziyang89/dupchecker)
[![UI](https://img.shields.io/badge/UI-Tauri%202%20%2B%20WebView2-blueviolet.svg)](https://github.com/ziyang89/dupchecker)

![浅色主题](screenshot-light.png)

![深色主题](screenshot-dark.png)

## 功能

- **两种判重方式**：
  - **内容相同**：SHA-256 完全一致，逐字节确认过，删掉多余的副本不会丢数据。
  - **名称相似**：`photo.jpg` 与 `photo (1).jpg`、`方案.docx` 与 `方案_v2.docx` 这类名字相近的文件。只是「长得像」，内容不一定相同，所以**默认不勾选**，需要你自己确认。
- **不误判连号文件**：`IMG_0001.jpg … IMG_0500.jpg`、`track-01.mp3 …`、按日期编号的日志这类有规律的连号，不会被当成「名称相似」。
- **快**：Rust 核心；只对「大小相同」的文件算哈希，先各读开头 64 KB 粗筛，开头一样的才整份读完。
- **Arke 风格界面**（配色与设计语言致敬开源项目 [Koimsurai/Arke](https://github.com/Koimsurai/Arke)）：亚克力窗口 + 中性纸面 + 橙色信号色，发丝线分隔、圆角浮层、橙色浅底选中行，不使用渐变；**跟随系统深色 / 浅色模式**（也可手动切换），自定义标题栏，高 DPI 下不模糊。系统不支持亚克力时自动退回纯色纸面。
- **预览**：选中文件能直接看到图片缩略图（取自 Windows 资源管理器）、类型、修改时间、位置和哈希。
- **安全删除**：默认移入回收站，可恢复；「永久删除」需要两次确认，并且每次启动都回到关闭状态。
- **有依据的建议**：每组默认保留最早修改的那一个，其余预选；也可以改成保留最新的、文件名最短的或路径最短的。
- **完整键盘操作**：`F5` 重扫、`Esc` 停止、方向键 + 空格勾选、回车打开、右键菜单。

## 和旧版本不一样的地方（v2.3）

- **核心改用 Rust 重写**（`core/`，独立 crate，不依赖界面，可单独使用）：判重规则与原 Python 版逐条一致，原来的回归用例全部移植并保留（45 个）。
- **界面全新重做**：从 tkinter 换成 Tauri 2 的 WebView2 界面；v2.3 对照真机 Arke 调整成「左侧栏（判重方式 / 高级选项）+ 主面板（路径栏 / 结果 / 底部状态条）」布局，中性纸面 + 少量橙色点缀（浅色 `#c2410c` / 深色 `#fb923c`），文件行带彩色类型图标，亚克力窗口透出桌面壁纸的轻微磨砂感；没有渐变，所有原有功能（筛选、搜索、详情预览、右键菜单、删除确认、设置记忆……）都保留。
- 旧版 Python + tkinter 实现完整保留在 [`legacy-python/`](legacy-python/) 目录，方便对照。
- 设置文件仍是 `%LOCALAPPDATA%\DupChecker\settings.json`，旧版设置直接沿用。

## 下载与使用

### 方式一：直接下载 exe

到 [Releases](https://github.com/ziyang89/dupchecker/releases/latest) 下载 `DupChecker.exe`，双击即可运行；仓库里的 [`dist/DupChecker.exe`](dist/DupChecker.exe) 也是最新构建，不进 Release 也能直接下。

> 单文件、无需安装（约 4.8 MB）。需要系统自带的 WebView2 运行时（Windows 11 默认已有；Windows 10 一般也随 Edge 装好了）。

### 方式二：源码运行 / 构建

需要 Rust 工具链（Windows 上推荐 MSVC 目标）和 WebView2：

```bash
cd core && cargo test              # 跑核心回归测试
cd ../src-tauri && cargo run       # 直接启动（前端是纯静态文件，不需要 npm）
```

打包发布版 exe（单文件，产物在 `src-tauri/target/release/dupchecker.exe`，可改名为 `DupChecker.exe`）：

```bash
cd src-tauri
cargo build --release
```

> 也可以用 `cargo install tauri-cli` 后执行 `cargo tauri build` 生成安装包。
> 如果项目放在含中文的路径下且使用 GNU 工具链（`x86_64-pc-windows-gnu`），`windres` 可能打不开图标文件——把源码放到纯英文路径构建即可，或改用 MSVC 工具链。
> 用 GNU 工具链构建时，`src-tauri/shim/` 里的转发壳会把 WebView2Loader 一起编进 exe（首次运行时释放到 `%LOCALAPPDATA%\DupChecker\`），所以产物仍然是单文件；MSVC 工具链则直接静态链接，不需要这个壳。

## 使用说明

1. 选择要检查的文件夹（可以手动输入路径，或点「浏览…」），按回车或点「开始扫描」。
2. 扫描时进度条显示当前阶段、已读取的数据量、速度和预计剩余时间，随时可以停止。
3. 结果按组列出。点文件名前面的方框勾选要删除的文件，点组标题上的方框可以整组勾选或整组保留；前面的箭头用来折叠 / 展开这一组。
4. 选中一个文件，右侧会显示预览和详细信息，可以直接打开、在资源管理器中定位或复制路径。
5. 点「移入回收站 (N)」。删除前会列出清单让你确认；如果里面有名称相似的文件、或者某一组被整组删光，会用警告提醒你。

| 操作 | 说明 |
| --- | --- |
| `F5` / 路径框里按回车 | 重新扫描 |
| `Esc` / 「停止扫描」 | 停止扫描（或关闭弹窗 / 菜单） |
| 方向键 + `空格` | 选中行并勾选 / 取消勾选 |
| 回车 / 双击文件 | 用默认程序打开 |
| 双击组标题 | 折叠 / 展开 |
| 右键 | 打开、在资源管理器中显示、复制路径、勾选 / 取消勾选 |

**筛选和搜索**：「全部 / 内容相同 / 名称相似」按钮按类型筛选，搜索框按文件名或路径过滤。

**高级选项**（平时收起，点「高级选项 ▾」展开）：

- **忽略小于**：跳过太小的文件，下次扫描生效。
- **保留**：改变「每组保留哪一个」的建议。没被手动改动过的组会跟着变，你动过的组保持原样。
- **跳过隐藏和系统文件**：默认开启，`desktop.ini`、`Thumbs.db` 这类不参与比对。
- **主题**：跟随系统 / 浅色 / 深色（标题栏右上角的小太阳 / 月亮也能一键切换）。

设置保存在 `%LOCALAPPDATA%\DupChecker\settings.json`。程序出错时的详细信息写在同一个目录的 `%LOCALAPPDATA%\DupChecker\error.log`。

## 测试

```bash
cd core
cargo test
```

`core/tests/parity.rs` 逐条移植了旧版 `test_dupcore.py` 的回归用例（归一化、哈希组、名称组、系统文件、进度与取消、删除），共 45 个（另加 3 个单元测试）；回收站相关的测试默认跳过（会真的往回收站放文件），需要时设置环境变量 `DUPCHECKER_TEST_TRASH=1` 再运行。

## 文件结构

| 路径 | 说明 |
| --- | --- |
| `core/` | **Rust 核心**（`dupchecker-core` crate）：扫描 / 判重 / 删除，不依赖界面，可单独使用 |
| `core/src/scan.rs` | 遍历文件夹、哈希粗筛 + 精读、文件名聚簇、进度与取消 |
| `core/src/name.rs` | 文件名归一化（副本 / 版本标记）与连号模板 |
| `core/src/similarity.rs` | 文件名相似度（与 Python `difflib.SequenceMatcher.ratio` 一致） |
| `core/src/delete.rs` | 送回收站（`SHFileOperationW`）与永久删除 |
| `core/tests/parity.rs` | 核心回归测试（45 个用例） |
| `src-tauri/` | Tauri 2 外壳：命令、事件、窗口、缩略图、设置读写 |
| `src-tauri/src/main.rs` | 暴露给前端的命令（校验 / 扫描 / 取消 / 删除 / 选文件夹 / 缩略图 / 窗口…） |
| `src-tauri/src/thumbnail.rs` | 向资源管理器要缩略图（`IShellItemImageFactory`）→ PNG |
| `src-tauri/src/winutil.rs` | 圆角窗口、系统亚克力背景、窗口位置、打开 / 定位文件、剪贴板、注册表类型名 |
| `src-tauri/src/settings.rs` | 设置的读写与校验（兼容旧版格式） |
| `src-tauri/shim/webview2_loader_shim.c` | GNU 工具链下的 WebView2Loader 静态转发壳（把 DLL 编进 exe，首次运行释放到 `%LOCALAPPDATA%\DupChecker\`），保证单文件 |
| `src/` | **界面**：纯静态 HTML / CSS / JS，不需要 npm 或打包步骤 |
| `src/index.html` | 页面结构（左侧栏 + 主面板）+ 内联 SVG 图标（含文件类型图标） |
| `src/styles.css` | Arke 风格主题（浅色 / 深色两套 CSS 变量：半透明纸面、发丝线、橙色信号色、文件类型配色、圆角浮层；无渐变） |
| `src/app.js` | 状态与交互逻辑（扫描、勾选、筛选、搜索、详情、删除确认…） |
| `screenshot-light.png` / `screenshot-dark.png` | README 用的界面截图 |
| `legacy-python/` | 旧版 v1.2 的 Python + tkinter 实现（留作对照） |
| `HANDOFF.md` | 交接文档：架构、算法要点、踩坑记录、发版流程 |
| `LICENSE` | CC BY-SA 4.0 全文 + 署名区 |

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
