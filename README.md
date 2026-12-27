```
 ____   _____     _     ____   __  __   _____
|  _ \ | ____|   / \   |  _ \ |  \/  || ____|
| |_) ||  _|    / _ \  | | | || |\/| ||  _|
|  _ < | |___  / ___ \ | |_| || |  | || |___
|_| \_\|_____|/_/   \_\|____/ |_|  |_||_____|
```

# Win10 风格剪贴板 for KYLIN

> 复刻 Windows 10 自带「Win+V 剪贴板历史」的桌面工具，面向银河麒麟桌面 V10（UKUI 3.x / X11）与同类国产 Linux 桌面。GTK3 + X11，**零第三方 Python 依赖**。

## 界面预览

| Win10 原生精简版（默认，380×560） | 增强版（648×440） |
|:---:|:---:|
| ![Win10 原生精简版](assets/preview.png) | ![增强版](assets/preview-enhanced.png) |

精简版：标题栏「剪贴板」+「全部清除」+ 设置齿轮，单列竖排灰底圆角条目，左侧缩略图/图标、两行文本预览、右侧图钉+叉号（仅悬停显示；已固定条目非悬停时常显右上角蓝色实心图钉，等宽占位避免布局抖动），与原生 Win+V 形态一致。增强版：分类标签、搜索框、状态栏、三列卡片、数字徽章、固定筛选。两种样式在设置窗口单选**即时生效并实时预览**，无需点保存。

## 背景与定位

依据《深度调研_WinV剪贴板历史_银河麒麟_20261222.md》（[IMA 笔记](https://ima.qq.com/note/open/aanmvykfabtdk?webFrom=10001041&plt=2)）的取证结论及本机实测；功能对照与静态审计见 [AUDIT.md](AUDIT.md)：

- **本机实测（银河麒麟 V10 2403）**：按 Super+V **什么也呼不出来**，系统未绑定该快捷键，亦无 Win10 式剪贴板历史面板。
- 银河麒麟 V11 2603 的 Super+V 才是「智能剪切板」内容转换浮窗（图转文 / 文转图），并非历史面板；V10 侧边栏剪切板（Win+A）实测很难用——只有一个历史列表，点击条目没反应、无法上屏（无法粘贴回当前输入框），且重启自动清空、无 Win+V 直呼、无搜索与固定。
- 本工具补齐 Win10 式入口与能力：**Super+V 直呼历史面板、多格式原格式粘回、固定置顶、搜索（增强版）、数字键快速粘贴**，并针对政务终端补充隐私模式、自动清除、应用排除、重启清空等合规开关。
- 全程本地运行，不进行任何云同步或跨设备剪贴板共享。

## 功能

| 类别 | 能力 |
|---|---|
| 双样式可切换 | **Win10 原生精简**（380×560 小面板，标题栏「剪贴板」+「全部清除」+ 设置齿轮，**单列竖排灰底圆角条目**，左侧缩略图/图标、两行文本预览、右侧图钉+叉号，与原生 Win+V 形态一致）与**增强版**（648×440，分类标签、搜索框、状态栏、三列卡片、数字徽章、固定筛选）在设置窗口单选**即时生效并左侧实时预览**，无需点保存 |
| Win10 复刻 | 白色浮层面板、圆角卡片网格、悬停显隐的图钉/删除按钮（已固定条目常显蓝色实心图钉）、1-9 快速粘贴（仅面板聚焦时生效，不全局抓取数字键，不影响输入法选词）、Esc 关闭 |
| 多格式 | 文本（UTF8_STRING / STRING / TEXT）、富文本 HTML、图片（PNG/JPEG/BMP 统一转 PNG 缓存）、文件（text/uri-list）、链接；动态采集源应用公布的全部内容格式（含 text/rtf、application/x-qt-mime-raw-data 等专有格式），原始字节无损透传；链接用完整 URL 预览，文件路径同时兼容 `/` 与 `\` |
| 采集鲁棒性 | XFixes 选区变化即时抓取 + 每 3 秒主动内容轮询（`poll_ms`），兼容 UKUI 剪贴板代理长期持有固定 owner 的场景；轮询重复内容不刷新排序 |
| 原格式粘回 | 按条目采集时的原始 targets 声明 `GtkClipboard` 数据，自动恢复唤起前焦点窗口并注入 Ctrl+V |
| 历史管理 | SQLite WAL 增量写入、内容指纹去重、80 ms 合并窗口、固定置顶、单条删除、全部清除（保留固定）、历史上限、自动清除 |
| 检索 | 关键词搜索（文本/文件名/HTML）、分类筛选（全部/文本/图片/文件/链接）、仅显示固定 |
| 合规 | 隐私模式（不记录）、关闭磁盘持久化（仅内存）、重启清空未固定条目、按 WM_CLASS 排除应用、无云同步 |
| 运维 | 单实例守护进程、系统托盘图标、Win10 风格设置窗口、登录自启、环境自检、异常显式通知（stderr + 桌面通知，30 秒节流） |

## 环境要求

- 系统：银河麒麟 V10 SP1/SP2/SP3 或 UKUI 3.x，X11 会话（Wayland 见下方限制）
- 运行时：`/usr/bin/python3`（3.8+）、GTK 3.24、libX11、libXfixes、libXtst、gdk-pixbuf SVG loader
- **零第三方 Python 包**：UI 用系统 PyGObject，X11 底层通过 ctypes 直通系统动态库，缩略图用 GdkPixbuf

## 安装与运行

```bash
chmod +x install.sh
./install.sh check      # 环境自检（热键抓取、XFixes 监听、存储统计）
./install.sh test       # 运行核心单元测试
./install.sh install    # 用户级安装（写 ~/.config/autostart，无需 root）

# 直接启动守护进程
/usr/bin/python3 winv/main.py

# 运行时功能探针：向真实剪贴板注入标记载荷，验证守护进程端到端捕获无损
# （专治"采集静默停摆"类线上故障；会临时占用剪贴板约 8 秒并自动清理测试条目）
/usr/bin/python3 winv/main.py --selftest
```

启动后按 **Win+V**（即 Super+V）唤出面板（再次按只刷新列表）；按 **Esc** 或**鼠标点击面板外任意处**收起，点击托盘图标亦可唤出。

### Win+V 的可靠性与「从零呼出」

**热键归属**：默认由本进程自己 `XGrabKey` 抢占 Super+V，按键即刻唤出（实测注入按键后面板即时出现）。

**为什么需要常驻**：X11 下任何进程要响应全局按键都必须自己抢占，而抢占只在**进程存活期间**有效。进程不在时无人接管按键，这是「Win+V 毫无反应」的根因。对策是把「进程消失」窗口压到最小：

| 机制 | 作用 |
|---|---|
| `systemd --user` 服务（`Restart=always`，`RestartSec=2`） | 进程被 kill/崩溃后 2 秒内自动拉起，热键随即恢复（实测 kill -9 后自动重建进程并重新抢占成功） |
| 登录自启 | 同一服务 `WantedBy=default.target`，登录后自动运行，无需手动启动 |
| `main.py --toggle / --show / --settings` + 控制套接字 | 外部程序/桌面项可直接唤起面板或打开设置（Unix 域套接字，毫秒级） |

安装：`./install.sh install` 会自动注册 systemd 用户服务（无 systemctl 时退回 XDG autostart）。

**踩过的坑（保留记录，避免重蹈）**：

1. **判定「组合是否被占用」只能用 BadAccess(error_code=10)**：现代 libX11 的 `XGrabKey` **恒返回 1**，返回值不可用于判断成败，失败只以异步 X 错误形式出现。本项目已按此实现（`x11.grab_hotkey` / `x11.probe_grabbed`）。
2. **`XErrorEvent` 字段顺序必须与 Xproto.h 一致**：`error_code` 位于偏移 32。写错顺序会读到 serial 而非错误码，导致占用判定失真（本项目已修正）。
3. **不能把热键交给 UKUI 桌面会话接管**：`ukui-settings-daemon` 的 dconf 自定义快捷键（`/org/ukui/desktop/keybindings/customN/`）在 X11 下**只占用按键、不派发动作**——实测登记 `Meta+V` 后 Super+V 确实被抢占（BadAccess 确认），但按下时动作脚本**根本没有被调用**（日志无任何记录），热键因此彻底失灵。该能力保留为设置里的实验选项，**默认关闭**。
4. **UKUI 快捷键的 binding 语法必须写 `Meta`**（`Meta+v` / `Meta+V`），不能写 `Super`——解析走 GTK 的 egg 加速键解析器，`<Super>v`、`Super+V` 等写法抢占失败（实测全掩码扫描确认按键仍然空闲）。参照物：UKUI 窗口管理器在 `~/.config/kglobalshortcutsrc` 里用 `Meta+D` 表示 Super。
5. **同一 (keycode, modifiers) 组合只允许一个客户端 grab**：桌面接管后本进程不得重复抢占，否则 BadAccess。



## 测试体系

静态分析（ruff/mypy）只能覆盖代码模式与类型，无法发现动态缺陷。本项目的测试分三层，各司其职：

| 层级 | 文件 | 抓什么 |
|---|---|---|
| 核心单元测试 | `tests/test_core.py` | 配置互斥不变量、存储层、策略白名单 |
| **状态机逻辑测试** | `tests/test_logic.py` | 用可编程假剪贴板模拟故障：属主进程死亡（`request_targets` 永不回调）时看门狗必须释放 `_busy` 并显式通知；忙时重试而非丢弃；自写指纹过滤；隐私模式与排除应用拦截 |
| **往返集成测试** | `tests/test_roundtrip.py` | 真实 X11 剪贴板：多格式（文本/HTML/RTF/私有格式/PNG）写回 → 采集 → 逐格式字节比对 |

运行方式：`/usr/bin/python3 -m unittest discover -s tests -v`（共 20 项；集成测试无显示环境时自动跳过）。

补充：`watchdog_ms` 配置项控制采集看门狗时限（默认 3200ms），测试中调短以加速。

## 开发工具

```bash
# 重新生成 README 中的两张界面示意图（离线渲染，不启动守护进程、不抓全局按键）
/usr/bin/python3 tools/render_previews.py

# 为 GitHub 账号下所有非 fork 仓库的 README 统一添加老派字符画头部
# （需 gh CLI 已登录；已有头部自动跳过；无 README 自动创建）
/usr/bin/python3 tools/add_ascii_headers.py [GitHub 用户名]

# 静态检查
ruff check .
mypy winv
```

`tools/render_previews.py` 内置 6 类互不重复的样例数据（终端命令、网页链接、富文本 HTML+RTF、图片、多文件、短信验证码），并顺带承担界面回归截图职责。

`tools/add_ascii_headers.py` 通过 GitHub Contents API 直改各仓库默认分支，字符画统一取自本仓库 README 顶部，保证全账号风格一致。

## 快捷键

| 按键 | 功能 |
|---|---|
| Win+V / Super+V | 唤出 / 刷新剪贴板历史面板 |
| 1–9 | 粘贴对应编号的第 1–9 条（仅面板聚焦时；增强版搜索框聚焦时让位于输入） |
| Esc / 点击面板外 | 收起面板 |
| Ctrl+F | 聚焦搜索框（仅增强版） |
| 鼠标左键点击卡片 | 原格式粘贴到原窗口 |
| 悬停条目后右上角图钉 / × | 固定（置顶）/ 删除单条；已固定条目的蓝色实心图钉非悬停时常显 |
| 标题栏「全部清除」 | 清除所有未固定条目（固定条目保留） |

## 配置与存储

配置文件：`~/.config/winv-clipboard/config.json`
历史数据库：`~/.local/share/winv-clipboard/history.db`（SQLite WAL）
缩略图缓存：`~/.cache/winv-clipboard/thumbs/`

设置窗口（面板右上角齿轮）可调整：界面样式（Win10 原生精简 / 增强版）、全局热键、**由桌面会话接管热键**（实验性，本机实测桌面不派发动作，默认关闭）、历史上限（默认 50）、历史记录策略（三选一互斥：**保存历史到磁盘 / 仅本次会话记录 / 隐私模式**）、重启清空、自动清除（分钟）、排除应用（WM_CLASS 子串）、登录自启。托盘图标菜单「设置…」亦可进入。

除用户配置的全局热键（默认 Super+V）外，程序**不抓取任何数字键或字母键**，输入法选词与日常输入不受影响。

## 合规与安全提示

1. **默认本地保存，无云同步、无跨设备共享**。但 SQLite 持久化会在磁盘留存案卷文字、身份证号、口令等敏感内容，锁屏后他人或运维账号按 Win+V 可回溯。
2. X11 下任意进程均可读取 `CLIPBOARD` 且无审计留痕；这是 X11 协议固有特性，与本机工具无关。
3. 政务/执法办公机建议：开启「隐私模式（不记录）」或「重启时清空未固定条目」，必要时设置自动清除与敏感应用排除；涉密终端请勿擅自安装第三方剪贴板历史工具，须经单位信息化管理部门许可。
4. 「清空当前选区」与「清空历史数据库」是两件事，请分别处理；固定条目在全部清除后仍保留。

## Wayland 限制

Wayland 隔离边界禁止客户端向任意窗口注入输入或抢焦点，本工具在 Wayland 下将退化为「写回剪贴板后由用户自行 Ctrl+V」，且全局热键需经 xdg-desktop-portal GlobalShortcuts 或合成器私有接口。当前版本面向 X11 设计，建议在 UKUI X11 会话部署。

## 项目结构

```
winv-clipboard/
├── install.sh              # 用户级安装/卸载/自检/测试
├── winv/
│   ├── main.py             # 单实例守护进程与控制器
│   ├── x11.py              # ctypes 封装 libX11/libXfixes/libXtst
│   ├── clipboard.py        # 多格式采集与原格式写回
│   ├── store.py            # SQLite WAL 历史存储
│   ├── config.py           # JSON 配置
│   └── ui.py               # Win10 风格 GTK3 面板、设置与托盘
├── tests/
│   ├── test_core.py        # 核心层单元测试
│   ├── test_logic.py       # 采集状态机逻辑测试（假剪贴板模拟故障）
│   └── test_roundtrip.py   # 真实剪贴板往返集成测试
├── tools/
│   ├── render_previews.py   # 离线渲染两种界面示意图（README 配图）
│   └── add_ascii_headers.py # 批量为 GitHub 仓库 README 添加老派字符画头部
└── assets/
    ├── preview.png         # Win10 原生精简版示意（380×560）
    └── preview-enhanced.png # 增强版示意（648×440）
```

## 卸载

```bash
./install.sh uninstall          # 移除自启与菜单，保留历史数据
./install.sh uninstall --purge  # 同时清除配置、历史与缓存
```
