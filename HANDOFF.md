# 交接文档 — 重复文件检查器 (DupChecker)

> 写给接手这个项目的人（或未来的自己）。读完这份文档，你应该能独立完成：改代码、跑测试、打包、发版。
>
> 最后更新：2026-12-22 · 对应版本：v1.2

---

## 一、这是什么

一个 Windows 桌面端的重复文件查找工具。特点：**纯 Python 标准库 + tkinter，零第三方依赖**，打包成单文件 exe 后双击即用，不需要装 Python、不需要联网。

| 项 | 值 |
| --- | --- |
| 仓库 | https://github.com/ziyang89/dupchecker |
| 当前版本 | v1.2（Release 里有 exe 附件） |
| 许可证 | CC BY-SA 4.0（可商用，须署名 + 衍生作品同许可） |
| 运行时依赖 | 无（tkinter 是标准库） |
| 构建时依赖 | pyinstaller、pillow（仅生成图标时需要） |
| 代码量 | 约 4400 行 Python |

---

## 二、三分钟上手

```bash
# 1. 直接跑源码（需要带 tkinter 的 Python，Windows 官方安装包自带）
python dupchecker_gui.py

# 2. 跑回归测试（纯标准库，不需要 pytest）
python -m unittest test_dupcore

# 3. 打包成单文件 exe
pip install pyinstaller
pyinstaller --noconfirm --distpath dist_gui --workpath build_gui 重复文件检查器.spec
```

产物：`dist_gui/重复文件检查器.exe`

---

## 三、目录结构

```
重复文件检查器/
├── dupchecker_gui.py          入口，21 行，只负责 import App 并启动
├── dupcore.py                 核心逻辑：扫描 / 判重 / 删除（无 UI 依赖，可单独 import 使用）
├── dupui/                     界面层
│   ├── app.py                 主窗口（1700 行）：布局、扫描与删除流程、事件绑定
│   ├── theme.py               配色（浅色/深色 Palette）、字体、ttk 样式
│   ├── art.py                 用代码画 PNG（勾选框、开关、图标等），不依赖 Pillow
│   ├── widgets.py             自绘控件：圆角卡片、圆角输入框、进度条、滑块、细滚动条
│   └── preview.py             向 Windows 要文件缩略图（IShellItemImageFactory，后台线程）
├── test_dupcore.py            核心逻辑回归测试（451 行，覆盖判重/删除/进度/取消）
├── build_icon.py              生成 appicon.ico + appicon_master.png（双文档+放大镜，需要 Pillow）
├── appicon.ico                程序图标（多尺寸）
├── appicon_master.png         1024×1024 主图，同时用于窗口标题栏图标
├── verify_icon.py             启动 exe，验证标题栏/任务栏图标句柄非零
├── 重复文件检查器.spec         PyInstaller 打包配置
├── screenshot-light.png       浅色主题截图（README 用）
├── screenshot-dark.png        深色主题截图（README 用）
├── sponsor.png                赞赏码（README 末尾）
├── README.md                  面向用户的项目说明
├── LICENSE                    CC BY-SA 4.0 全文 + 署名区
└── dist_gui/                  打包产物（已提交进仓库，方便直接下载）
```

**分层原则**：`dupcore.py` 绝不 import tkinter，界面层绝不自己算哈希。想加"命令行版"或"定时扫描服务"，直接 import dupcore 即可，不用碰 UI。

---

## 四、判重算法要点

### 内容判重（可靠，默认勾选）

```
① 按文件大小分组          ← 大小不同的必然不同，不用读盘
② 只对「同大小且非 0 字节」的文件算哈希
③ 粗筛：先只读开头 64 KB   ← 开头就不一样的，没必要整份读完
④ 精读：开头一致的才读完整文件算 SHA-256
⑤ 哈希相同 → 成组
```

关键常量（`dupcore.py` 顶部）：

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

**两道防误报保险**：

1. **只在同扩展名之间比较**：`IMG_0421.JPG` 与 `IMG_0421.CR2` 是同一张照片的两种格式，不是重复。
2. **排除连号系列**（`name_template` 把数字换成 `#`）：`IMG_0001`/`IMG_0002`、`track-01`/`track-02`、`2024-01-01.log` 模板相同 → 只是编号相邻的不同文件。归一化后同名文件超过 `SERIES_LIMIT` 个也视为各目录自带的同类资源（几十个 `config.json`、`cover.jpg`）不报。

**聚簇**（`_cluster_by_name`）：并查集。先按归一化名完全相同归并，再在同目录同扩展名内做 `difflib.SequenceMatcher` 模糊匹配（阈值默认 0.8），传递性自动生效。

### 删除

- **默认送回收站**：`SHFileOperationW` + `FOF_ALLOWUNDO`，整批一次调用（最多 500 个/批），失败再逐个重试核对结果。
- **永久删除**：`os.remove`，只读文件先 `chmod` 再删一次。UI 上需要两次确认，且每次启动都重置为关闭状态。
- 已不存在的文件直接记为「文件已不存在」，不算失败。

---

## 五、踩过的坑（改代码前务必看）

### 1. tkinter / ttk

| 坑 | 说明 |
| --- | --- |
| **主题必须是 `clam`** | `vista` 主题下系统绘制，改不了强调色/选中色。`clam` 才能模拟 Win11 Fluent。 |
| **复选框颜色选项名** | 是 `indicatorbackground` / `indicatorforeground`，**不是** `indicatorcolor`（后者静默无效，查不出错）。用 `st.element_options("Checkbutton.indicator")` 查真实选项名。 |
| **滑块长度** | `sliderlength` 挂在 `Scale.trough` 元素上，不是 Scale 本身。 |
| **白色控件别放白色容器上** | 「浏览」按钮曾经是白底放白卡片上，靠 1px 描边区分，高 DPI 下几乎看不见。已改成浅灰底 `#ececec`。教训：靠底色差，不要靠描边。 |
| **高 DPI** | 进程 DPI-aware 后字体按点数放大，但 geometry 和像素参数不缩放 → 默认窗口装不下。解法：`_ui_scale = max(1, winfo_fpixels("1i")/96)`，所有像素参数过 `px()` 缩放，默认窗口 = 1060×760 × scale，上限屏幕 92%/88%。 |
| **模拟高 DPI 测试** | 必须在 `_build_style` 前设 `tk scaling`；在 `__init__` 前打补丁会因 `self.tk` 未初始化而递归爆炸。 |
| **沙箱截图不可信** | tkinter 逻辑坐标与 ImageGrab 物理坐标有 DPI 偏移（物理 ≈ 逻辑 × 1.13），像素采样验证会出错。以实机反馈为准。 |

### 2. Windows API

| 坑 | 说明 |
| --- | --- |
| **`SHFILEOPSTRUCTW` 必须自然对齐** | 实测 64 位下按 1 字节对齐传参会导致访问冲突崩溃。用 ctypes 默认对齐，别加 `_pack_ = 1`。 |
| **窗口圆角** | `DwmSetWindowAttribute(hwnd, 33, &2, 4)`（`DWMWCP_ROUND`）。老系统静默忽略，无需判断。 |
| **云盘按需文件** | OneDrive「按需文件」有 `FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS` 等标志，一读就会触发下载。已排除出内容比对（只计入 `cloud_only` 统计）。 |
| **符号链接 / 目录联接** | 不跟随（`is_junction` 判断）。否则 junction 成环可能让递归扫描无限循环。 |

### 3. 打包

| 坑 | 说明 |
| --- | --- |
| **spec 必须打包 `appicon_master.png`** | 只打包 `appicon.ico` 会导致打包版**头部图标静默缺失**（`resource_path` 取不到返回 `None`，不报错）。已在 spec 的 `datas` 里补上。 |
| **打包版 grep 不到字符串是正常的** | exe 里的 Python 源码被 zlib 压缩，在 exe 里 grep 关键字查不到 ≠ 功能缺失。验证要靠源码级测试 + exe 启动成功 + 图标句柄非零。 |
| **ttk 控件不是独立子窗口** | 枚举窗口句柄只能看到 1 个 `TkChild`，查不到按钮文字，属正常现象。 |

### 4. 算法

| 坑 | 说明 |
| --- | --- |
| **0 字节文件要跳过** | 空文件哈希全同，`waste = 0`，只会产生噪音分组且默认被勾选 → 用户误删一堆空文件。 |
| **`autojunk=False`** | `SequenceMatcher` 默认开启 autojunk，对 >200 字符的文件名会失真。必须显式关掉。 |

---

## 六、开发环境

**本机可用的构建环境**（重要：会话间环境会被重置）：

```
C:/Users/ziyan/.workbuddy/binaries/python/envs/py312
```

这是基于**系统 Python 3.12**（`C:/Users/ziyan/AppData/Local/Programs/Python/Python312`，tkinter 8.6 完好）建的隔离 venv，装了 pyinstaller 6.22.2。

**为什么不直接用托管的 Python 3.13**：托管的 `Lib/tkinter` 与 tcl/tk DLL 在会话间被清掉过，`import tkinter` 直接 `ImportError`，无法打包 GUI。**后续打包统一用 `envs/py312`，旧的 `envs/default` 已废，勿用。**

打包命令（注意：必须先 unset 会话变量，否则 pyinstaller 子进程会继承到奇怪的环境）：

```bash
unset CODEBUDDY_SESSION_ID CLAUDE_SESSION_ID
C:/Users/ziyan/.workbuddy/binaries/python/envs/py312/Scripts/pyinstaller.exe \
    --distpath dist_gui --workpath build_gui --noconfirm 重复文件检查器.spec
```

图标需要重新生成时（改配色/图形才需要）：

```bash
pip install pillow
python build_icon.py     # 产出 appicon_master.png + appicon.ico
```

---

## 七、测试

```bash
python -m unittest test_dupcore          # 全量
python -m unittest test_dupcore -v       # 看每个用例
```

覆盖范围（约 40 个用例）：

- **归一化**：副本标记、版本标记、裸编号保留、词内子串不误伤、连号模板
- **哈希组**：跨目录同内容、同大小不同内容（含开头相同）、0 字节、`min_size`、保留策略取最早、不可读文件跳过
- **名称组**：副本标记、编号后带副本标记、文档版本、相机连号不报、计数器跨目录重置、同扩展名限制、图库下载的括号编号、多目录同名、相似名需同目录、阈值、传递性、系列成员不桥接其他文件、哈希组不重复报为名称组
- **系统文件**：隐藏/系统文件跳过、不跳过时保留、隐藏目录、回收站目录永不进、非递归
- **进度与取消**：各阶段字节进度、精读只统计需全读的文件、大文件哈希中途取消、哈希前取消、目录不存在
- **删除**：永久删除、只读文件永久删除、空列表、批量回收站

> 回收站相关测试默认跳过（会真的往回收站放文件），需要时设 `DUPCHECKER_TEST_TRASH=1` 再跑。

**改完判重逻辑一定要跑这个测试**——判重规则很细，肉眼很难验证。

---

## 八、发版流程

```
① 改代码 → python -m unittest test_dupcore 全绿
② python dupchecker_gui.py 手动点一遍（浅色/深色各看一次）
③ 重新打包 exe（命令见第六节）
④ python verify_icon.py  ← 确认 exe 启动 + 图标句柄非零
⑤ 更新 README（如有功能变化）+ 截图（如有 UI 变化）
⑥ git add -A && git commit -m "..." && git push
⑦ GitHub 网页新建 Release，打 tag（v1.x），上传 dist_gui/重复文件检查器.exe
```

**版本号习惯**：`v1.0` 首发 → `v1.1` 反选 + Win11 改造 → `v1.2` 深色模式 + UI 重构 + 连号误判修复。

---

## 九、已知限制（已知且可接受，不用当成 bug）

| 限制 | 原因 |
| --- | --- |
| 超长路径（>260 字符）的文件会被静默跳过 | Windows API 限制 |
| 只支持 Windows | 回收站、缩略图、文件属性都依赖 Win32 API |
| 送回收站逐文件时速度一般 | 换稳定性；整批调用已优化到 500/批 |
| exe 无代码签名 | 首次运行会触发 SmartScreen「未知发布者」提示，属正常 |
| 部分杀软可能拦截永久删除 | 预期行为，不是程序问题 |
| 名称相似组的「可释放空间」只是估算 | 内容未必相同，删之前要看预览确认 |

---

## 十、排错速查

| 现象 | 先查这里 |
| --- | --- |
| 打包后标题栏图标没了 | spec 的 `datas` 是否含 `appicon_master.png` |
| 高 DPI 下窗口显示不全 / 字被截断 | `px()` 缩放是否漏了某个像素参数 |
| 复选框勾选后没有蓝底 | 是否用了 `indicatorcolor`（无效），应为 `indicatorbackground` |
| 扫描卡死在某阶段 | 是否碰到超大目录（`FUZZY_BUCKET_LIMIT`）、云盘按需文件、junction 成环 |
| 相机照片被误报成重复 | 连号模板逻辑（`name_template`）是否被破坏 |
| 用户反馈删了文件 | 先看 `%LOCALAPPDATA%\DupChecker\error.log`；默认是回收站，可从回收站恢复 |
| `ImportError: No module named 'tkinter'` | 用了托管 Python 3.13 环境，改用 `envs/py312` |

程序运行时的数据位置：

```
%LOCALAPPDATA%\DupChecker\settings.json   设置（窗口位置、各项选项）
%LOCALAPPDATA%\DupChecker\error.log       异常堆栈
```

---

## 十一、交接注意

1. **GitHub 账号**：`ziyang89`。历史对话里曾明文出现过 classic PAT（`ghp_` 开头），**如果还没撤销请立刻去 Settings → Developer settings → Personal access tokens 撤销**。日常推送建议用 Git Credential Manager 或新 token，别把 token 写进仓库。
2. **许可证是 CC BY-SA 4.0**：允许商用，但任何人（包括你自己）分发时必须署名 `ziyang89` 并保留协议链接；衍生作品必须用同样的协议。LICENSE 文件末尾有署名区，不要删。
3. **`dist_gui/重复文件检查器.exe` 是提交进仓库的**（10.8 MB），方便用户不进 Release 也能直接下。改代码后记得重新打包并一起提交，否则仓库里的 exe 会和源码不一致。
4. **赞赏码 `sponsor.png`** 显示在 README 末尾，是原作者的个人收款码。若这个项目换了维护者，记得换成新的码或整段删掉。
5. **`.workbuddy/` 目录是开发过程记忆**（已被 gitignore），里面记录了每次改动的原因和踩过的坑。删掉不会影响程序，但会丢失历史上下文——建议留着。

---

## 十二、还能做什么（如果想继续）

按性价比排序，都还没做：

| 想法 | 说明 |
| --- | --- |
| 扫描结果导出 CSV/JSON | 便于大批量核对，`scan_folder` 的返回结构已经是现成的 |
| 命令行模式 | `dupcore` 完全无 UI 依赖，加个 `--scan` / `--delete` 参数即可，可做定时任务 |
| 硬链接去重 | 内容相同的文件用硬链接替代，省空间又不丢文件（比删除更激进） |
| 多文件夹同时扫描 | 现在一次只能选一个根目录 |
| 记住扫描历史 | 现在每次启动都是空结果 |
| 代码签名 | 消除 SmartScreen 警告，但需要买证书（约 $100/年），个人项目通常不值 |

**不建议做的**（做过又砍掉的）：历史页预估卡片、调价提醒订阅类功能——这类"提醒/订阅"依赖服务端，与「纯本地零依赖」的定位冲突。
