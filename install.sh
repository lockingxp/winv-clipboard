#!/usr/bin/env bash
# Win10风格剪贴板 for KYLIN —— 银河麒麟 V10 / UKUI 用户级安装脚本（无需 root）
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY="/usr/bin/python3"
APP_NAME="winv-clipboard"
AUTOSTART_DIR="${HOME}/.config/autostart"
APPS_DIR="${HOME}/.local/share/applications"
DESKTOP_FILE="${AUTOSTART_DIR}/${APP_NAME}.desktop"
MENU_FILE="${APPS_DIR}/${APP_NAME}.desktop"

usage() {
    cat <<EOF
用法: $0 {install|uninstall|check|test}

  install    检查依赖并配置登录自启（用户级，不改动系统目录）
  uninstall  移除自启与菜单项（保留历史数据；加 --purge 同时清除配置与历史）
  check      运行环境自检
  test       运行全部单元与集成测试
EOF
}

check_deps() {
    echo "== 环境自检 =="
    if [ ! -x "$PY" ]; then
        echo "错误: 未找到系统 Python ${PY}" >&2
        return 1
    fi
    "$PY" -V
    if ! "$PY" -c "import gi; gi.require_version('Gtk','3.0'); from gi.repository import Gtk; import sqlite3, ctypes" 2>/dev/null; then
        echo "错误: 缺少 GTK3/PyGObject，请安装 python3-gi gir1.2-gtk-3.0" >&2
        return 1
    fi
    if [ "${XDG_SESSION_TYPE:-x11}" != "x11" ]; then
        echo "警告: 当前非 X11 会话 ($XDG_SESSION_TYPE)，全局热键与自动粘贴将受限"
    fi
    "$PY" "${ROOT_DIR}/winv/main.py" --check
}

do_install() {
    check_deps
    mkdir -p "$AUTOSTART_DIR" "$APPS_DIR"
    local exec_line="Exec=${PY} ${ROOT_DIR}/winv/main.py"
    cat > "$MENU_FILE" <<EOF
[Desktop Entry]
Type=Application
Name=Win10风格剪贴板 for KYLIN
Comment=Windows 10 style clipboard history
${exec_line}
Icon=winv-clipboard
StartupWMClass=cn.kylin.winvclipboard
Terminal=false
Categories=Utility;
EOF
    echo "== 已安装 =="
    echo "菜单项:   ${MENU_FILE}"
    # 登录自启：优先 systemd --user（崩溃/被杀后 2 秒自动拉起，保证热键常驻）
    if command -v systemctl >/dev/null 2>&1 && \
       "$PY" "${ROOT_DIR}/winv/main.py" --install-service; then
        rm -f "$DESKTOP_FILE"
        echo "自启动项: systemd --user 服务 winv-clipboard.service（自动重启保活）"
    else
        cat > "$DESKTOP_FILE" <<EOF
[Desktop Entry]
Type=Application
Name=Win10风格剪贴板 for KYLIN
Comment=Windows 10 style clipboard history for UKUI/Kylin
${exec_line}
Icon=winv-clipboard
StartupWMClass=cn.kylin.winvclipboard
X-GNOME-Autostart-enabled=true
X-UKUI-AutoRestart=true
NoDisplay=true
EOF
        echo "自启动项: ${DESKTOP_FILE}"
    fi
    echo "立即启动: ${PY} ${ROOT_DIR}/winv/main.py"
    echo "唤出面板: Win+V（热键由本进程抢占，守护进程常驻即可用）"
}

do_uninstall() {
    pkill -f "${ROOT_DIR}/winv/main.py" 2>/dev/null || true
    "$PY" "${ROOT_DIR}/winv/main.py" --uninstall-service 2>/dev/null || true
    rm -f "$DESKTOP_FILE" "$MENU_FILE"
    echo "已移除自启动与菜单项"
    if [ "${1:-}" = "--purge" ]; then
        rm -rf "${HOME}/.config/${APP_NAME}" "${HOME}/.local/share/${APP_NAME}" "${HOME}/.cache/${APP_NAME}"
        echo "已清除配置、历史数据库与缩略图缓存"
    else
        echo "历史数据保留于 ~/.local/share/${APP_NAME}；如需彻底清除请加 --purge"
    fi
}

case "${1:-}" in
    install)   do_install ;;
    uninstall) do_uninstall "${2:-}" ;;
    check)     check_deps ;;
    test)      "$PY" -m unittest discover -s "${ROOT_DIR}/tests" -v ;;
    *)         usage; exit 1 ;;
esac
