# 全面审计报告 —— Win10风格剪贴板 for KYLIN

审计日期：2026-12-23（首轮） / 2026-12-23（续审：Win+V 热键专项，见第五节）
审计对象：`winv-clipboard/`（Python 3.8.10 + GTK3 + X11，零第三方 Python 依赖，共 11 个源文件 / 3354 行；另有 5 个测试文件 / 512 行）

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
| `desktop_hotkey.py` | UKUI 桌面 dconf 自定义快捷键的读写（Super→Meta 语法转换、条目增删查） | 完整 | `install()` / `remove()` |
| `control.py` | Unix 域套接字控制通道（`show`/`toggle`/`settings`/`ping`），供 CLI 与桌面动作转发 | 完整 | `ControlServer` |
| `tests/` | 核心层单元测试 | 29 项通过 | `test_core.py`、`test_logic.py`、`test_roundtrip.py`、`test_hotkey.py` |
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

## 五、Win+V 热键专项续审（用户实测报障驱动）

用户两轮反馈：「热键不好用，尺寸怎么也变大了，改错了啊」→「热键还是没反映」。本节逐层记录排查链条与结论，**含本项目自身的三处实现缺陷**。

### 5.1 缺陷一：`XErrorEvent` 字段布局错误（本轮最严重）

`x11.py` 原先手工声明的 `XErrorEvent` 把 `serial` 排在 `resourceid` 之前，与 `Xproto.h` 真实布局不符，导致读取 `error_code` 时实际取到**偏移 24 处的 serial 低位**而非**偏移 32 处的错误码**——这正是"热键抓取失败却报告成功"的根因之一。

修正后按真实协议排序，并以原始字节对照验证：

| 场景 | 真实 `error_code` | 修正后读到的值 | 修正前读到的值 |
|---|---|---|---|
| 通用错误（测试注入） | 3 | 3 ✅ | 7 ❌ |
| BadAccess（键被抢占） | 10 | 10 ✅ | 7 ❌ |

`BadAccess = 10`，`request_code = 33`（`X_GrabKey`），与实测一致。

### 5.2 缺陷二：误信 `XGrabKey` 返回值

libX11 中 `XGrabKey` **恒返回 1**，返回值完全不能用于判定成败；失败表现为异步 X 错误（BadAccess）。已重写为两个公共函数：

- `grab_hotkey(dpy, root, keycode, mods_list)` —— 逐组合 grab 后 `XSync`，从错误队列判定哪些组合被占用，返回 `(成功集合, 被占用集合)`；
- `probe_grabbed(dpy, root, keycode, mods_list)` —— 探测组合是否已被其它客户端抢占，命中即立刻 ungrab 自身抓取，避免"假冲突"。

模块级错误处理器不再静默吞错，改为保留最近 32 条错误码供诊断（`_x11_errors`）。

### 5.3 缺陷三：把热键交给 UKUI 桌面会话接管（方向性错误，已回退）

曾尝试把 Super+V 登记为桌面自定义快捷键（dconf `/org/ukui/desktop/keybindings/customN/`），由桌面常驻进程抢占按键。**实测结论：桌面只占用按键，不派发动作。**

- 抢占确实生效：登记后本进程 `XGrabKey` 立即收到 BadAccess，证明按键被桌面独占；
- 但按键时**动作脚本根本没有被调用**——`~/.local/share/winv-clipboard/hotkey.log` 在用户真实按键时没有任何 `action` 记录，只有我手工执行的记录。

因此该能力降级为设置中的实验选项「由桌面会话接管热键（实验性）」，**默认关闭**（`config.py` 的 `hotkey_desktop` 默认 `False`），并在 UI 中直接写明本机实测结论，避免用户再被坑。

附带确认：GTK egg 加速键解析器要求 Super 必须写 `Meta`——`Meta+v` / `Meta+V` 抢占成功，而 `<Super>v`、`Super+v`、`Super+V`、`<Super><V>` 全部失败；且单条写入后需等待数秒才生效。

### 5.4 已排除路径：`XRecord`（服务器级按键记录）

`XRecord` 是 X11 下唯一能绕开"焦点窗口"限制的按键记录途径，但**本机 libXtst 不可用**：

1. `XRecordCreateContext` 的 `ranges` 参数实为**指针数组**，传连续 `XRecordRange` 数组 → libXtst 内部按指针遍历 → **SIGSEGV**（gdb 定位到 `libXtst+0x15c1` 的 `movzbl (%rax)`）；
2. 改传指针数组后不再崩溃，但 `XRecordEnableContext` 报 **BadValue**，回调触发 0 次。

结论：本机无路可走，**已把 XRecord 相关代码（含结构体、原型、监听线程、回调）整体移除**，不留段错误风险在守护进程里。

### 5.5 XTEST 的能力边界（实测）

XTEST 合成按键**能**激活**本进程自己**持有的被动 grab——实测注入 Super+V 后面板立即出现（窗口数 0→1）；但**不能**激活其它客户端（如 UKUI 桌面）持有的 grab。这意味着 XTEST 只能用于自测，不能作为热键替代方案。

### 5.6 「从零呼出」的真实边界与本项目采取的方案

**X11 被动 grab 必须在有客户端在场时才存在**：进程被杀时，其 X 连接销毁，键盘 grab 一并失效，而桌面又已被证明只占用不派发——因此**单靠 `XGrabKey` 无法实现真正的冷启动**，这是协议层面的硬约束，不存在"补一个 API"就能解决的做法。

本项目改为把"冷启动窗口"压到用户无感：

| 机制 | 实现 | 实测 |
|---|---|---|
| 进程保活 | systemd `--user` 服务：`Restart=always` + `RestartSec=2` + `RestartPreventExitStatus=0` + `WantedBy=default.target` | `kill -9` 后 4 秒内新 PID 自动拉起，并重新抢占 Super+V 成功 |
| 登录自启 | systemd `default.target` 优先，缺失时退回 XDG autostart `.desktop` | 安装脚本双轨，避免双实例 |
| 命令唤起 | Unix 域套接字 `~/.local/share/winv-clipboard/control.sock`，协议 `show`/`toggle`/`settings`/`ping` | 命令送达、ping 不转发、失效 socket 文件自动替换 |
| 桌面动作转发 | 动作脚本优先 `kill -USR1 <pid>` 直达守护进程 | 实测 **4ms** 响应；进程不在时才走冷启动回退 |

### 5.7 同批修复的两处 UI 回归

- **设置窗口尺寸**：新增实验项后窗口从 440×520 涨到 **440×751**（用户报"尺寸变大"）→ 改为 `ScrolledWindow` 包裹 + `set_size_request(440, 520)`，实测回到 **440×520**。
- **缩略图不一致**：增强版原用 `Gtk.Image.new_from_file(thumb)` 原图加载，大图撑爆卡片、看起来"没有缩略图"（用户报"增强版没有略缩图"）→ 新增统一 helper `load_thumbnail_image(item, box)`，用 `GdkPixbuf.Pixbuf.new_from_file_at_scale(path, w, h, True)` 等比缩放并居中；精简版 72×44、增强版 168×54，两种样式共用同一实现。
- **齿轮图标**：原 `SVG_GEAR` 呈太阳状 → 替换为标准 24×24 Material 8 齿齿轮路径（`fill-rule="evenodd"` 中心镂空），已渲染验证。

## 六、收口验证清单

- `ruff check winv tests`：All checks passed
- `mypy winv tests`：Success: no issues found in 14 source files
- `python3 -m unittest discover -s tests -q`：Ran 29 tests OK
- `python3 winv/main.py --check`：热键抓取成功 / XFixes 监听可用 / Python 3.8.10 / X11
- 真机交互：Win+V 唤出与刷新、Esc 与点击面板外收起、数字键粘贴、图钉固定、全部清除、搜索、设置互斥单选——均实测通过
- 热键专项：XTEST 注入 Super+V 唤出成功（窗口数 0→1）；`kill -9` 守护进程后 4 秒内 systemd 自动恢复并重新抢占按键
- 常驻进程：审计结束后未留后台进程，Super+V 全局抓取已释放
