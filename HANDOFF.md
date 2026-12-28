# 交接文档 — 重复文件检查器 (DupChecker) v2.3

> 写给接手这个项目的人（或未来的自己）。读完这份文档，你应该能独立完成：改代码、跑测试、构建、发版。
>
> 最后更新：2026-12-28 · 对应版本：v2.3（Rust 核心 + Arke 风格亚克力界面）

---

## 一、这是什么

一个 Windows 桌面端的重复文件查找工具。

- **核心**：Rust crate `dupchecker-core`（`core/`），只做扫描 / 判重 / 删除，不依赖任何界面，可以单独拿去做命令行或服务。
- **外壳**：Tauri 2（`src-tauri/`），负责窗口、事件、系统对话框、缩略图、剪贴板、设置读写。
- **界面**：`src/` 下的纯静态 HTML / CSS / JS（不需要 npm，不需要打包步骤），Arke 风格（暖色亚克力窗口 + 中性纸面 + 橙色信号色，配色取自开源项目 Koimsurai/Arke 的 `crates/ui/src/theme.rs`），不使用任何渐变。
- **旧版**：v1.2 的 Python + tkinter 实现完整保留在 `legacy-python/`，判重规则以它为准，回归用例也是从它的 `test_dupcore.py` 逐条移植来的。

| 项 | 值 |
| --- | --- |
| 仓库 | https://github.com/ziyang89/dupchecker |
| 当前版本 | v2.3 |
| 许可证 | CC BY-SA 4.0（可商用，须署名 + 衍生作品同许可） |
| 运行时依赖 | Windows 自带的 WebView2（Win11 默认有） |
| 构建依赖 | Rust 工具链（推荐 MSVC 目标）、Tauri 2 的 crate 依赖 |
| 代码量 | Rust 核心约 1500 行、Tauri 外壳约 700 行、前端约 2000 行 |

---

## 二、三分钟上手

```bash
# 1. 核心回归测试（纯 Rust，不需要界面环境）
cd core && cargo test

# 2. 直接启动应用（前端是静态文件，Tauri 会把 ../src 嵌进二进制）
cd src-tauri && cargo run

# 3. 发布版单文件 exe
cd src-tauri && cargo build --release
# 产物: src-tauri/target/release/dupchecker.exe（可改名 DupChecker.exe 分发）
```

程序运行时的数据位置（与旧版一致）：

```
%LOCALAPPDATA%\DupChecker\settings.json   设置（窗口位置、各项选项）
%LOCALAPPDATA%\DupChecker\error.log       异常堆栈 / 前端报错
```

---

## 三、目录结构

```
dupchecker/
├── core/                      Rust 核心（dupchecker-core）
│   ├── Cargo.toml
│   ├── src/
│   │   ├── lib.rs             导出接口
│   │   ├── scan.rs            遍历、哈希粗筛/精读、文件名聚簇、进度与取消
│   │   ├── name.rs            文件名归一化（副本/版本标记）与连号模板
│   │   ├── similarity.rs      difflib.SequenceMatcher.ratio 的忠实复刻
│   │   ├── delete.rs          回收站（SHFileOperationW）/ 永久删除
│   │   └── human.rs           human_size
│   └── tests/parity.rs        45 个回归用例（移植自 legacy-python/test_dupcore.py）
├── src-tauri/                 Tauri 2 外壳
│   ├── Cargo.toml
│   ├── tauri.conf.json        窗口（无边框、1120×760、最小 880×600）、CSP、打包图标
│   ├── capabilities/default.json   主窗口权限（窗口控制、dialog 插件）
│   ├── icons/                 应用图标（icon.ico + 各尺寸 png）
│   ├── shim/webview2_loader_shim.c  GNU 工具链下的 WebView2Loader 静态转发壳（见踩坑记录）
│   └── src/
│       ├── main.rs            命令与事件：设置、扫描、删除、选文件夹、缩略图、窗口、错误日志
│       ├── settings.rs        settings.json 读写（兼容旧版格式与校验规则）
│       ├── thumbnail.rs       IShellItemImageFactory → PNG → data URL
│       └── winutil.rs         圆角窗口、显示器/窗口位置、打开/定位、剪贴板、注册表类型名
├── src/                       界面（纯静态，无构建步骤）
│   ├── index.html             页面结构（左侧栏 + 主面板）+ 内联 SVG 图标（含文件类型图标）
│   ├── styles.css             Arke 风格主题（浅/深两套 CSS 变量、半透明纸面、发丝线、橙色信号色、文件类型配色、弹窗、动效）
│   ├── app.js                 全部状态与交互逻辑
│   └── icon.png               标题栏与空状态用的应用图标
├── legacy-python/             v1.2 的 Python + tkinter 实现（对照用，不再维护）
├── dist/DupChecker.exe        最新发布版单文件 exe（提交进仓库，方便直接下载）
├── screenshot-light.png / screenshot-dark.png
├── sponsor.png / LICENSE / README.md / HANDOFF.md
```

**分层原则**：`core` 绝不依赖界面或 Tauri；`src-tauri` 只做「把核心能力暴露成命令 + 系统集成」；`src` 不直接碰文件系统，全部通过 `invoke` 走 Rust。

---

## 四、判重算法要点（与旧版逐条一致）

### 内容判重（可靠，默认勾选）

```
① 按文件大小分组          ← 大小不同的必然不同，不用读盘
② 只对「同大小且非 0 字节」的文件算哈希
③ 粗筛：先只读开头 64 KB   ← 开头就不一样的，没必要整份读完
④ 精读：开头一致的才读完整文件算 SHA-256
⑤ 哈希相同 → 成组
```

关键常量（`core/src/scan.rs` / `core/src/name.rs` 顶部）：

| 常量 | 值 | 作用 |
| --- | --- | --- |
| `PARTIAL_BYTES` | 64 KB | 粗筛读取量 |
| `SERIES_LIMIT` | 8 | 归一化后同名超过 8 个 → 当作系列文件/同类资源，不参与名称匹配 |
| `FUZZY_BUCKET_LIMIT` | 400 | 同目录同扩展名文件数超过 400 → 跳过模糊匹配，避免 O(n²) 卡死 |
| `EXCLUDE_DIRS` | `$recycle.bin`、`system volume information` | 永不进入的系统目录 |

### 文件名判重（不可靠，默认不勾选）

**归一化**（`normalize_name`）：去掉末尾的副本/版本标记，`photo.jpg` / `photo(1).jpg` / `photo - 副本.jpg` / `report_final.pdf` / `report_v2.pdf` 都会归一化成同一个基名。

- **去掉**：`(1)`、`[2]`、`v2`、`copy`、`final`、`new`、`副本`、`复制`、`最终`
- **不去掉**：`_1`、`-1` 这类裸编号（否则 `IMG_0001`~`IMG_0500` 会全变成一个名字）
- 英文词要求左右不紧挨字母数字，所以 `copyright`、`newest` 不会被误伤
- 实现注意：Rust `regex` 不支持 lookbehind，`strip_version` 和 `strip_copy_tail` 用「先匹配、再手工检查边界」的方式复刻了 Python 的 `(?<![a-z0-9])` 语义

**两道防误报保险**：

1. **只在同扩展名之间比较**：`IMG_0421.JPG` 与 `IMG_0421.CR2` 是同一张照片的两种格式，不是重复。
2. **排除连号系列**（`name_template` 把数字换成 `#`）：`IMG_0001`/`IMG_0002`、`track-01`/`track-02`、`2024-01-01.log` 模板相同 → 只是编号相邻的不同文件。归一化后同名文件超过 `SERIES_LIMIT` 个也视为各目录自带的同类资源（几十个 `config.json`、`cover.jpg`）不报。

**聚簇**（`cluster_by_name`）：并查集。先按归一化名完全相同归并，再在同目录同扩展名内做 `similarity::ratio` 模糊匹配（阈值默认 0.8），传递性自动生效。

**相似度**（`core/src/similarity.rs`）：忠实复刻 Python `difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()`，`2*M/(len(a)+len(b))`，M 是最长匹配块递归拆解后的匹配字符总数。

### 删除

- **默认送回收站**：`SHFileOperationW` + `FOF_ALLOWUNDO`，整批一次调用（最多 500 个/批），失败再逐个重试核对结果。
- **永久删除**：`fs::remove_file`，只读文件先去掉只读属性再试一次。
- 已不存在的文件直接记为「文件已不存在」，不算失败。
- `windows-sys` 的 `SHFILEOPSTRUCTW` 是自然对齐的（不要自己重定义成 `#[repr(packed)]`）。

---

## 五、界面（Arke 风格）要点

### 视觉

- **不使用任何渐变**：没有 `linear-gradient` / `radial-gradient`，没有彩色光斑、没有渐变文字。滑块进度条用「轨道 + 填充条」两个纯色元素实现（`#threshold-fill` 宽度由 `updateThresholdUI()` 设置），不要改回渐变背景。
- 配色（Arke 调色板）：浅色 `--bg` 半透明纸面 `rgba(243,243,243,.70)`、`--surface rgba(251,251,251,.80)`、`--overlay #ffffff`、`--text #1b1b1b`、`--signal #c2410c`；深色 `--bg rgba(16,16,18,.72)`、`--surface rgba(24,25,27,.82)`、`--overlay #222326`、`--text #cdd0d5`、`--signal #fb923c`。
- 层次靠「墨色透明度」：发丝线 `--line` 约 10%（深色 9%）、悬停底 `--wash` 4.5%、选中行/当前筛选项/勾选/开关用橙色信号色（选中底 `--signal-wash` 浅色 12% / 深色 20%）；语义色：保留 = 绿 `#107c10` / `#6ccb5f`，名称相似 = 琥珀 `#875000` / `#f2c661`，危险 = 红 `#c4314b` / `#f07a8c`。
- 颜色全部走 CSS 变量：`:root` 是浅色，`[data-theme="dark"]` 整套替换。加新组件时**只用变量，不写死颜色**；面板圆角 14px、控件 10px、药丸/徽标 999px。
- **亚克力窗口**：`tauri.conf.json` 里主窗口 `"transparent": true`；`main.rs` 的 setup 里调 `window_vibrancy::apply_acrylic(&window, None)`（Win11 22H2+ 走 `DWMWA_SYSTEMBACKDROP_TYPE = DWMSBT_TRANSIENTWINDOW`，Win10 1809+ 退回 `SetWindowCompositionAttribute`），结果记在 `AppState.backdrop_ok`。前端 `init()` 调 `backdrop_supported`，拿不到就把 `html[data-backdrop="solid"]` 设成纯色纸面（`#f3f3f3` / `#101012`）。`html, body` 背景透明，`.app` 用 `var(--bg)` 的半透明纸面。
- 主题切换时前端调 `set_window_theme(dark)`，Rust 写 `DWMWA_USE_IMMERSIVE_DARK_MODE`，让亚克力底色跟着深浅切换。
- 布局（v2.3 对照真机 Arke 后调整）：`.shell` 里是「左侧栏 `.sidebar`（直接铺在窗口纸面上）+ 主面板 `.main-panel.glass`」。侧栏放判重方式开关、相似度滑块和可折叠的高级选项（`#btn-advanced` / `#advanced-row` 仍在，只是位置挪到侧栏）；主面板从上到下是路径栏 `.path-row`、内容区 `.stage`（四个 pane）、底部状态 / 操作条 `.actionbar`（`border-top` 发丝线，不再单独一张卡片）。没有 `backdrop-filter`。
- 橙色只做点缀（和 Arke 一样克制）：主按钮、开关、勾选框、选中行浅底（`--signal-wash`）、进度条 / 滑块、分组图标（`#i-docs` 橙 = 内容相同、`#i-approx` 琥珀 = 名称相似）、详情原因胶囊。统计数字、分组标题、文件名、摘要一律中性墨色；当前筛选项是「白底 + 发丝线」的胶囊（`.pill.active`），不是橙色。
- 文件行带彩色类型图标：`app.js` 里的 `FILE_KINDS` 按扩展名归类，`kindIconHtml()` 输出 `<svg class="ico file-kind k-*">`，颜色走 `--k-*` 变量（取 Arke 标签色板：图片紫、PDF 红、文档蓝、表格绿、音频青、视频粉、压缩包黄、代码靛、程序灰）。「建议保留」的文件名保持墨色加粗，行尾一个绿色小对勾 `.keep-ico`。
- 标题栏是自定义的（`decorations: false`）：品牌图标是内联 SVG（`#i-docs`）放在橙色方块里，拖动区用 `data-tauri-drag-region`，按钮调用 `window.__TAURI__.window.getCurrentWindow()` 的 `minimize / toggleMaximize / close`。
- 窗口圆角靠 `DwmSetWindowAttribute(hwnd, 33, DWMWCP_ROUND)`（`winutil.rs`），老系统自动忽略。
- 设计过程：先在工作区做了 `design/arke-mockup.html`（仿 Arke 风格，不在仓库里），用户确认「Arke 默认橙 + 真亚克力」后实现 v2.2；之后用户在真机上打开 Arke 对比，v2.3 又按真机截图调整了布局（侧栏 + 主面板）、橙色用量和文件类型图标。纸面透明度也调得更接近实色（`--bg` .86 / `--surface` .93），只在窗口边缘轻微透壁纸。

### 前端结构（`src/app.js`）

- 全局 `state`：`settings / busy / pane / groups / checked / filterKind / search / selectedKey / stats / thumbs / fileTypes …`。
- 三个面板：`idle`（空状态）、`scan`（进度）、`notice`（没有重复 / 已停止 / 出错）、`results`（结果 + 详情）。
- 结果树是普通 DOM（`.row` 行，事件委托在 `#tree` 上），不重绘整棵树的操作（勾选）只改对应行的 class / `data-state`。
- 分组对象 `g` 上有缓存：`_keeper / _keeperPolicy`（按保留策略缓存建议保留的文件），删除后要把它们置空。
- 扫描 / 删除走 Tauri 事件：`scan-progress`、`scan-done`、`scan-cancelled`、`scan-error`、`delete-progress`、`delete-done`、`close-requested`。
- 弹窗、右键菜单、下拉菜单全部是自绘的（没有用系统 messagebox / 原生菜单），浮层用 `--overlay`（浅色纯白 / 深色 `#222326`）+ 发丝线 + 大投影，风格统一。

### 关键流程与命令

| 前端动作 | 命令 / 事件 | 说明 |
| --- | --- | --- |
| 启动 | `get_settings` → `backdrop_supported` → `app_ready` | `app_ready` 里按设置恢复窗口位置并显示窗口（窗口初始 `visible: false`，避免白屏闪一下）；`backdrop_supported` 决定用亚克力还是纯色纸面 |
| 切换主题 | `set_window_theme(dark)` | 同步 `DWMWA_USE_IMMERSIVE_DARK_MODE`，亚克力底色跟着换明暗 |
| 开始扫描 | `validate_scan` → `start_scan` | **必须先 validate 再切界面再 start**：空文件夹/瞬间完成的扫描会让 `scan-done` 事件抢在 `invoke` 的返回值之前到达，见「踩过的坑」 |
| 停止扫描 | `cancel_scan` | 设置 `AtomicBool`，核心在每块数据 / 每个文件处检查 |
| 删除 | `count_system_paths` → `start_delete` | 前端先弹确认框（含名称相似 / 整组删光 / 系统目录三类警告，永久删除再确认一次） |
| 缩略图 | `thumbnail(path, size)` | 异步命令，内部 `spawn_blocking` + COM，返回 `data:image/png;base64,…` |
| 打开 / 定位 / 复制 | `open_file` / `reveal_in_explorer` / `copy_text` | 直接调 Win32 |
| 关闭窗口 | `close-requested` 事件 → 保存设置 → `finalize_close` | Rust 在 `CloseRequested` 里 `prevent_close()` 并发事件给前端；前端确认（后台有任务时先问一句）后调 `finalize_close`，Rust 记下 `geometry` 再真正关闭 |

`withGlobalTauri: true`，所以前端直接用 `window.__TAURI__.core.invoke` / `event.listen` / `window.getCurrentWindow()`，不需要 npm 依赖。

### 设置兼容性

`settings.json` 的字段与旧版完全相同：`folder, recursive, hash, name, threshold, min_size, skip_system, keep, theme, detail, advanced, geometry`。
`settings.rs` 的 `load()` 逐字段检查类型，不合法就回退默认值；`threshold` 夹到 50~95；`min_size` 必须在 `{0, 1KB, 100KB, 1MB, 10MB}` 里；`keep` / `theme` 必须是已知值。

---

## 六、踩过的坑（改代码前务必看）

### 1. 构建环境

| 坑 | 说明 |
| --- | --- |
| **GNU 工具链 + 中文路径** | 用 `x86_64-pc-windows-gnu` 时，`windres`（mingw）打不开含中文的图标路径（`tauri-winres` 生成的 `resource.rc` 里是 UTF-8 路径，被按 ANSI 解释），报 `windres: can't open icon file ...: Invalid argument`。**把项目放到纯英文路径构建**，或改用 MSVC 工具链 |
| **rustup / cargo 目录也不能含中文** | 链接器 `ld` 读不了非 ASCII 的 sysroot 路径（报一堆 `cannot find C:\Users\…\.rustup\...\libstd-*.rlib`）。设 `RUSTUP_HOME` / `CARGO_HOME` 到纯英文目录（如 `C:\rust\...`） |
| **GNU 链接警告 `.rsrc merge failure: multiple non-default manifests`** | rustc 自带的默认 manifest 和 tauri-winres 的 manifest 冲突，ld 会保留其中一个。实测不影响运行与图标（exe 图标资源正常），MSVC 工具链下没有此问题 |
| **GNU 工具链的 exe 依赖 WebView2Loader.dll** | webview2-com-sys 只在 `target_env = "msvc"` 时静态链接 `WebView2LoaderStatic.lib`，MinGW 下是动态链接 `WebView2Loader.dll`（tauri-build 会把它拷到 target 目录，所以从 target 目录直接跑没问题，但单独拷走 exe 就报「找不到 WebView2Loader.dll」打不开）。`build.rs` 在 GNU 下用 gcc 编译 `shim/webview2_loader_shim.c`（内嵌 DLL 字节，首次调用释放到 `%LOCALAPPDATA%\DupChecker\WebView2Loader.dll` 再 `LoadLibraryW` 转发两个导出函数），打成 `libWebView2Loader.dll.a` 放进 webview2-com-sys 的库搜索目录，链接器优先选中它，exe 就不再依赖外部 DLL。可用 `objdump -p dist/DupChecker.exe \| grep "DLL Name"` 确认没有 `WebView2Loader.dll` |
| **单文件 exe 首次运行会写一个 DLL** | 上面那个壳会在 `%LOCALAPPDATA%\DupChecker\WebView2Loader.dll` 放一份 160 KB 的加载器（文件大小对就复用，不重复写）。这是预期行为，不要当病毒/残留删掉后报错——删了下次启动会自动重新释放 |
| **前端改动后要重新 `cargo build`** | 没有 dev server：`frontendDist: "../src"` 的文件在编译时被 `generate_context!` 嵌进二进制，改完 `src/` 要重新构建才生效 |
| **Tauri 2 权限** | 用 `window` API 的写操作（`minimize` / `toggleMaximize` / `close` / `startDragging` 等）必须在 `capabilities/default.json` 里显式加 `core:window:allow-*`；漏了会静默 reject |
| **亚克力窗口的透明链路** | 要看到亚克力，三处缺一不可：`tauri.conf.json` 主窗口 `"transparent": true`；setup 里 `window_vibrancy::apply_acrylic(&window, None)`；CSS 里 `html, body` 背景透明、`.app` 用半透明 `--bg`。任何一处是实色，WebView2 的白底就会把亚克力完全挡住 |
| **亚克力不支持的兜底** | `apply_acrylic` 失败（很老的 Win10、远程桌面等）时 `backdrop_supported` 返回 false，前端设 `html[data-backdrop="solid"]` 把 `--bg` / `--surface` 换成不透明纸面，否则透明窗口会直接透出桌面、字看不清 |
| **CDP 截图截不到亚克力** | `Page.captureScreenshot` 只截 WebView 内容，透明处会变成白色，看不出窗口背后的磨砂壁纸。验证亚克力要用系统级截图（工作区的 `tools/os-shot.ps1`，临时置顶窗口后 `CopyFromScreen`），并用 `DwmGetWindowAttribute(hwnd, 38)` 确认 `backdropType = 3`（transient/acrylic） |

### 2. 事件与生命周期

| 坑 | 说明 |
| --- | --- |
| **`scan-done` 抢跑** | 扫描很快时，`scan-done` 事件可能比 `start_scan` 的 `invoke` 返回更早到达前端，导致「先 msgDone 把界面切到结果页，后 onScan 的续行又把界面切回扫描页」并卡在扫描页。解法：校验拆成 `validate_scan`，前端先重置状态并切到扫描页，**再**调 `start_scan` |
| **无边框窗口的关闭** | 自定义关闭按钮不能直接 `close()`，否则绕过「后台任务确认」和「保存窗口位置」；统一走 `request_close` → `close-requested` 事件 → 前端 → `finalize_close` |
| **窗口位置单位** | `geometry` 里保存的是「内容区（`inner_size`）大小 + 窗口外框（`outer_position`）位置」的物理像素。Tauri 的 `set_size` 设的是内容区、`set_position` 对应外框，所以必须配对保存 / 恢复；用 `outer_size` 保存会每启动一次胀一圈（无边框窗口有 16×9 的隐形边框） |
| **缩略图与 COM** | `thumbnail` 是 async 命令 + `spawn_blocking`，函数内部 `CoInitializeEx(STA)` / `CoUninitialize`；不要在主线程同步调用 |
| **`rfd` 文件夹选择** | `tauri-plugin-dialog` 的 `blocking_pick_folder()` 放在 async 命令里（tokio 线程）没问题，不要在主线程调 |

### 3. 算法（与旧版相同，别改坏）

| 坑 | 说明 |
| --- | --- |
| **0 字节文件要跳过哈希** | 空文件哈希全同，`waste = 0`，只会产生噪音分组且默认被勾选 |
| **连号文件不能误报** | `name_template` 把数字换成 `#`，模板相同的一对不做模糊匹配；模板成员超过 8 个整组打上 series 标记 |
| **裸编号不能归一化掉** | `IMG_0001` 必须保留数字，否则所有照片变成同一个名字 |
| **相似度必须用 SequenceMatcher 语义** | 不是简单的 LCS / 编辑距离；`similarity.rs` 已按 difflib 的 `get_matching_blocks` 递归拆解实现，有单测 |
| **`\d` 与 lookbehind** | Rust `regex` 不支持 lookaround：版本号 / 副本标记的边界检查在 `name.rs` 里手工做，改正则时注意 |
| **`len(path)` 按字符数** | 排序 key 用 `chars().count()`（不是字节数），与 Python `len(str)` 一致 |

---

## 七、测试

```bash
cd core
cargo test            # 3 个单元测试 + 45 个回归用例（tests/parity.rs）
```

覆盖范围与旧版 `test_dupcore.py` 相同：归一化、哈希组、名称组、系统文件、进度与取消、删除。回收站测试默认跳过，设 `DUPCHECKER_TEST_TRASH=1` 后才真的往回收站放测试文件。

**改完判重逻辑一定要跑这个测试**——判重规则很细，肉眼很难验证。

前端没有单元测试，但可以用 WebView2 远程调试做端到端验证（开发时）：

```bash
# 启动应用时带上远程调试端口
WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS="--remote-debugging-port=9222" src-tauri/target/debug/dupchecker.exe
# 然后用任意 CDP 客户端（Chrome DevTools Protocol）执行 JS / 截图，验证界面状态
```

---

## 八、发版流程

```
① 改代码 → cd core && cargo test 全绿
② 手动点一遍（浅色 / 深色各看一次）：扫描、筛选、搜索、详情预览、右键菜单、删除、取消
③ cd src-tauri && cargo build --release（或 cargo tauri build 出安装包）
④ 把 target/release/dupchecker.exe 改名 DupChecker.exe：一份放 dist/DupChecker.exe 提交进仓库，一份上传到 Release
⑤ 更新 README（如有功能变化）+ 截图（如有 UI 变化）
⑥ git add -A && git commit -m "..." && git push
⑦ GitHub 网页新建 Release，打 tag（v2.x），上传 exe
```

**版本号习惯**：v1.0 首发 → v1.1 反选 + Win11 改造 → v1.2 深色模式 + UI 重构 + 连号误判修复 → v2.0 Rust 核心 + Tauri 界面 → v2.1 石墨工具风 + 墨黑主色（去掉全部渐变）→ v2.2 Arke 风格 + 亚克力窗口 + 橙色主色 → **v2.3 对照真机 Arke：侧栏 + 主面板布局、橙色克制、彩色文件类型图标**。

---

## 九、已知限制

| 限制 | 原因 |
| --- | --- |
| 只支持 Windows | 回收站、缩略图、文件属性、注册表都依赖 Win32 API |
| 需要 WebView2 运行时 | Tauri 的界面引擎；Win11 自带，Win10 一般随 Edge 已安装 |
| 亚克力窗口在 Win11 22H2+ 观感最佳 | 老 Win10 走旧的 SWCA 路径；完全不支持的系统（远程桌面等）自动退回纯色纸面 |
| 超长路径（>260 字符）的文件会被静默跳过 | Windows API 限制 |
| 送回收站逐文件时速度一般 | 换稳定性；整批调用已优化到 500/批 |
| exe 无代码签名 | 首次运行会触发 SmartScreen「未知发布者」提示，属正常 |
| 部分杀软可能拦截永久删除 | 预期行为，不是程序问题 |
| 名称相似组的「可释放空间」只是估算 | 内容未必相同，删之前要看预览确认 |
| 结果树是普通 DOM | 几万行级别的极端结果可能略卡（旧版 Treeview 也快不到哪去）；需要时可以做虚拟滚动 |
| 单选而非多选 | 右键菜单作用在右键的那一行；键盘方向键移动单行选中（旧版支持 Ctrl/Shift 多选，但所有操作都是单行语义） |

---

## 十、排错速查

| 现象 | 先查这里 |
| --- | --- |
| 启动后窗口一直不显示 | 前端 JS 报错导致没调 `app_ready`（Rust 3 秒后会自动兜底显示）；看 `%LOCALAPPDATA%\DupChecker\error.log` 和 WebView2 远程调试 |
| 扫描完界面卡在「准备中」 | 是不是又把 `start_scan` 当成「先校验再开扫」用了（见「事件抢跑」） |
| 改了 `src/` 没生效 | 重新 `cargo build`（前端是编译时嵌入的） |
| 窗口按钮点了没反应 | `capabilities/default.json` 是否缺对应的 `core:window:allow-*` |
| 构建时报 windres / ld 找不到路径 | 项目、`RUSTUP_HOME`、`CARGO_HOME` 是否有中文或空格；改用 MSVC 工具链 |
| 相机照片被误报成重复 | 连号模板逻辑（`name_template` / `mark_series`）是否被破坏，跑 `cargo test` |
| 用户反馈删了文件 | 先看 `%LOCALAPPDATA%\DupChecker\error.log`；默认是回收站，可从回收站恢复 |

---

## 十一、交接注意

1. **GitHub 账号**：`ziyang89`。历史对话里曾明文出现过 classic PAT（`ghp_` 开头），**如果还没撤销请立刻去 Settings → Developer settings → Personal access tokens 撤销**。日常推送建议用 Git Credential Manager 或新 token，别把 token 写进仓库。
2. **许可证是 CC BY-SA 4.0**：允许商用，但任何人（包括你自己）分发时必须署名 `ziyang89` 并保留协议链接；衍生作品必须用同样的协议。LICENSE 文件末尾有署名区，不要删。
3. **`legacy-python/` 是 v1.2 的完整源码**（含旧的 `dist_gui/` 打包配置说明），不要再往里加新功能；新功能一律加在 `core/` + `src-tauri/` + `src/`。
4. **赞赏码 `sponsor.png`** 显示在 README 末尾，是原作者的个人收款码。若这个项目换了维护者，记得换成新的码或整段删掉。

---

## 十二、还能做什么（如果想继续）

按性价比排序，都还没做：

| 想法 | 说明 |
| --- | --- |
| 扫描结果导出 CSV/JSON | `ScanResult` 已经是现成的 serde 结构，加一个命令 + 按钮即可 |
| 命令行模式 | `dupchecker-core` 完全无 UI 依赖，加一个 bin target 就能做 `--scan` / `--delete` |
| 硬链接去重 | 内容相同的文件用硬链接替代，省空间又不丢文件（比删除更激进） |
| 多文件夹同时扫描 | 现在一次只能选一个根目录 |
| 记住扫描历史 | 现在每次启动都是空结果 |
| 结果树虚拟滚动 | 极端大结果集（几万行）时的性能优化 |
| 代码签名 | 消除 SmartScreen 警告，但需要买证书（约 $100/年），个人项目通常不值 |
