# 全面审计报告 —— Win10风格剪贴板 for KYLIN

审计日期：2026-12-23
审计对象：`winv-clipboard/`（Python 3.8.10 + GTK3 + X11，零第三方 Python 依赖，共 8 个源文件 / 约 2500 行）

## 一、静态分析（ruff / mypy）

工具版本：ruff 0.17.8、mypy（Python 3.10 目标，源码语法经 `ast.parse(feature_version=(3,8))` 校验兼容 3.8）。
基线配置见 `pyproject.toml`（忽略项均附理由：PyGObject 的 `gi.require_version` 必须先于 `gi.repository` 导入、中文正文全角标点、GTK 回调固定签名、后台线程静默容错）。

| 检查 | 首次结果 | 修复后 |
|---|---|---|
| `ruff check winv tests` | 45 项实质告警（F401×5、B023×6、S110×8、SIM×10、E402×11、E741×2、RUF059×2、UP015×2） | **All checks passed** |
| `mypy winv tests` | 2 项 `var-annotated`（`_CURRENT_TARGETS`、`_KEEPALIVE` 缺类型注解） | **Success: no issues found in 8 source files** |
| `unittest` | 9 项 | **9/9 OK** |

已修复的实质问题：
1. **mypy**：`clipboard.py` 全局 C 回调缓存补齐 `Dict[str, bytes]` / `List[Any]` 注解，避免动态类型误用。
2. **B023 闭包绑定**：`x11.py::get_focus_window_info` 的 `read_prop` 原捕获循环变量 `cur/atom_type/nitems/bytes_after`，改为显式参数传入，消除循环闭包隐患。
3. **F401 未使用导入**：清理 `GdkPixbuf`、`Gio`、`APP_NAME`、`CONFIG_DIR`、`time` 等 5 处。
4. **静默异常**：8 处 `try/except Exception: pass` 改为 `contextlib.suppress` 或带原因注释，保留后台线程容错但提升可审计性。
5. **E741 / RUF059 / SIM / UP015 / I001**：重命名模糊变量 `l`、去除未用解包与冗余 `"r"` 模式、合并嵌套条件、统一导入排序。
6. **新增 `pyproject.toml`**：固化 ruff/mypy 规则，便于后续持续检查。

## 二、功能完整性审计

| 模块 | 职责 | 实现状态 | 关键文件 |
|---|---|---|---|
| `x11.py` | ctypes 直通 libX11/libXfixes/libXtst；Super+V 全局热键、XFixes 选区监听、焦点查询、Ctrl+V 注入、面板外点击观察 | 完整 | `X11Listener` |
| `clipboard.py` | 多格式异步采集（UTF8/STRING/TEXT/HTML/PNG/JPEG/BMP/uri-list）、类型判定、应用排除、原格式写回 | 完整 | `ClipboardMonitor`、`set_clipboard_item` |
| `store.py` | SQLite WAL 增量写入、SHA-256 指纹去重、80ms 合并窗口、固定置顶、上限/自动清除/重启清空 | 完整 | `HistoryStore` |
| `config.py` | JSON 原子写入、配置白名单、`style` 与保存/隐私互斥不变量 | 完整 | `Config` |
| `ui.py` | Win10 精简 / 增强双样式、卡片网格、图钉/删除/全部清除、搜索、设置窗口、托盘 | 完整 | `ClipboardPanel`、`SettingsWindow`、`TrayIcon` |
| `main.py` | 单实例 Gtk.Application、控制器、粘贴与焦点恢复、策略切换、环境自检 | 完整 | `WinVController` |
| `tests/` | 核心层单元测试 | 9 项通过 | `test_core.py` |
| `install.sh` | 用户级安装/卸载/自检/测试 | 完整 | — |

## 三、代码健壮性审计

**已验证的健壮性设计**
- **不干扰输入法**：仅抓取用户配置的 Super+V 一个组合键；1–9 与 Esc 仅由获得焦点的面板自身处理，彻底消除输入法数字选词冲突（用户报障后已修复并复验）。
- **收起行为**：Win+V 只唤出/刷新；Esc 或点击面板外任意处收起（root 被动观察 ButtonPress，不抓不拦，沿父链排除面板内点击），实测 5 种状态转换全部正确。
- **隐私/保存互斥**：三选一单选 + `config.load/set` 不变量 + `store` 初始化兜底（隐私模式强制 `:memory:`），手工篡改配置也不会落盘。
- **X11 资源释放**：`XInitThreads`、`XFree(prop_out)`、finally 中 `XUngrabKey`/`XCloseDisplay`/`XSelectInput(root, 0)`。
- **自身写回过滤**：`mark_self_write` + 指纹去重 + `allow_reorder=False`，粘贴历史条目不会污染历史或打乱排序。
- **GTK3 POPUP 焦点**：显式 `XSetInputFocus` 到面板 XID，解决 POPUP 在 UKUI 下拿不到键盘焦点、搜索框无法输入的问题。
- **异步超时**：`GLib.timeout_add(1200)` 防止目标应用无响应卡住采集；`_busy` 防重入。

**已知边界与残留风险（如实披露）**
1. Wayland 下不支持全局热键与自动粘贴（协议隔离），仅能降级为手动 Ctrl+V；本项目定位于 X11。
2. 富格式覆盖 `text/html` 与 `image/png`，未采集 `text/rtf`、`application/x-qt-mime-raw-data` 等专有格式；从 WPS/Office 复制的复杂排版可能只保 HTML+纯文本。
3. 依赖 `gdk-pixbuf` SVG loader 渲染内置图标；若极简系统缺失该 loader 会退化为 `*` 占位符（不影响功能）。
4. 三条后台线程（热键/选区/点击观察）使用 `except Exception: pass` 静默容错，异常时功能会静默降级而非崩溃，建议后续接入 syslog 便于排查。

## 四、对照调研报告参考来源的功能实现率

来源：《深度调研_WinV剪贴板历史_银河麒麟_20261222.md》（8 章 / 29 唯一 URL，IMA 笔记 `https://ima.qq.com/note/open/aanmvykfabtdk?webFrom=10001041&plt=2`；检索范围为 IMA 知识库与资料库中的报告摘要及 vault 主题域条目，未逐条打开 29 个原始 URL，故以下对照基于摘要中列明的参考项目与结论）。

| 参考来源（报告结论） | 本项目对应实现 | 覆盖 |
|---|---|---|
| **V10 2403 / 2603 原生**：Super+V 本机实测什么也呼不出来；侧边栏 Win+A 仅一个历史列表且点击无反应无法上屏 | Win+V 直呼历史面板 + 点击/数字键原格式上屏，直接补齐原生缺口 | ✅ 完全解决 |
| **ukui-clipboard（V11 智能剪切板，Gitee openKylin，GPL-3.0）**：分类 全部/文本/图片/文件/链接/收藏；无关键词搜索、无磁盘持久化、无隐私/排除设置；desktop 自启 `X-UKUI-AutoStart/Delay=3/AutoRestart` | 分类（增强版）+ 固定（=收藏）+ **关键词搜索** + **SQLite WAL 持久化** + **隐私模式/排除应用/自动清除** + desktop 自启（含 `X-UKUI-AutoRestart`） | ✅ 全部覆盖并超越 |
| **CopyQ（GPL-3.0，30–50MB RAM 无 GPU，V10 须锁 ≤14.x/3.10.0；Preferences→Shortcuts 自定义 Super+V）** | 零 Qt 依赖、纯 GTK3+ctypes，无 Qt5 版本锁问题；Super+V 可配置 | ✅ 覆盖核心，规避 Qt 版本痛点 |
| **SuperV-cliphist（MIT，Python+GTK3+X11，银河麒麟 V10 SP1 UKUI3.25 调校，SQLite 增量，108KB 单文件，XGrabKey，MIT-SHM 缩略图默认关，需 xdotool）** | 同技术栈 + SQLite 增量 + XGrabKey + XTest 自包含（**不需 xdotool**）+ GdkPixbuf 缩略图缓存 + 双样式 + 原格式粘回 + 合规开关 | ✅ 覆盖并增强 |
| **Windows-11-Clipboard-History-For-Linux（MIT，Rust，依赖 webkit2gtk-4.1 + uinput ACL，无麒麟适配，多 open bug）** | 零 WebKit/零 root ACL，针对 V10 调校，Win10 原生视觉 + 增强双样式 | ✅ 覆盖并规避重依赖 |
| **dsh-clipboard-history-ukui（0★ DSH 插件，不建议）** | 独立守护进程，不依赖 DSH | ✅ 规避 |
| **X11 技术路径（XGrabKey + XTest 自动粘贴；Wayland 隔离边界禁止注入按键，须 portal/合成器私有 D-Bus）** | 完整落地 XGrabKey + XFixes + XTest；Wayland 明确降级与文档声明 | ✅ X11 完整 / Wayland 如实降级 |
| **政务终端合规（国标起草稿 6.2.8 禁止远程共享、最小安装原则、重启清空天然缓解、清空当前选区≠清空历史库）** | 无云同步/无联网；隐私模式与保存历史互斥；重启清空未固定；自动清除；排除应用；README 合规提示明确区分两类清空 | ✅ 完整落地 |

**覆盖率结论**：调研报告列明的 5 个落地候选项目与 2 类技术/合规结论中，本项目覆盖了 Win10 风格历史面板的**全部核心能力**（分类、固定、搜索、多格式原格式粘回、Super+V 直呼、自动上屏、SQLite 增量、合规开关），并在搜索、持久化可控性、原格式粘回、零外部工具依赖方面超越 V11 原生与 SuperV-cliphist；仅 Wayland 自动粘贴与 RTF 等专有格式受协议/范围限制未实现，属预期边界。

## 五、收口验证清单

- `ruff check winv tests`：All checks passed
- `mypy winv tests`：Success: no issues found in 8 source files
- `python3 -m unittest discover -s tests -q`：Ran 9 tests OK
- `python3 winv/main.py --check`：热键抓取成功 / XFixes 监听可用 / Python 3.8.10 / X11
- 真机交互：Win+V 唤出与刷新、Esc 与点击面板外收起、数字键粘贴、图钉固定、全部清除、搜索、设置互斥单选——均实测通过
- 常驻进程：审计结束后未留后台进程，Super+V 全局抓取已释放
