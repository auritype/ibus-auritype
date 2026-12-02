#!/usr/bin/env python3
"""
IBus 环境诊断探针 (IBus Environment Probe)
"""

import sys
import os
import argparse
import gi   

try:
    gi.require_version('IBus', '1.0')
    gi.require_version('GLib', '2.0')
    from gi.repository import IBus, GLib
except ImportError:
    print("\033[91m[ERROR] 未找到 PyGObject 库，请安装 python3-gi / python3-gobject\033[0m")
    sys.exit(1)

# ANSI 颜色定义
GREEN = "\033[92m"
YELLOW = "\033[93m"
RED = "\033[91m"
BLUE = "\033[94m"
BOLD = "\033[1m"
RESET = "\033[0m"

def print_section(title):
    print(f"\n{BOLD}{BLUE}=== {title} ==={RESET}")

def print_kv(key, val, indent=4, status_color=None):
    prefix = " " * indent
    val_str = f"{status_color}{val}{RESET}" if status_color else str(val)
    print(f"{prefix}{key:<22}: {val_str}")

def get_active_engine_desc(bus):
    """通过 GLib MainLoop 泵取异步结果，同步获取当前全局激活的引擎描述"""
    if not hasattr(bus, "get_global_engine_async"):
        return None
        
    engine_desc = [None]
    loop = GLib.MainLoop()

    def _callback(bus_obj, res, user_data):
        try:
            # 兼容不同 IBus 版本的 finish 接口命名
            if hasattr(bus_obj, "get_global_engine_async_finish"):
                engine_desc[0] = bus_obj.get_global_engine_async_finish(res)
            elif hasattr(bus_obj, "get_global_engine_finish"):
                engine_desc[0] = bus_obj.get_global_engine_finish(res)
        except Exception:
            pass
        loop.quit()

    try:
        # 500ms 信号超时保护，防止 D-Bus 无响应阻塞
        GLib.timeout_add(500, loop.quit)
        bus.get_global_engine_async(-1, None, _callback, None)
        loop.run()
    except Exception:
        pass

    return engine_desc[0]

def main():
    parser = argparse.ArgumentParser(description="IBus 环境与引擎配置探针")
    parser.add_argument("filter", nargs="?", default="auri", help="过滤目标引擎关键词 (默认: auri)")
    parser.add_argument("-a", "--all", action="store_true", help="显示所有已注册的 IBus 引擎")
    args = parser.parse_args()

    # 1. 系统与桌面环境探针
    print_section("1. 桌面系统环境")
    desktop = os.environ.get("XDG_CURRENT_DESKTOP", "Unknown")
    session_type = os.environ.get("XDG_SESSION_TYPE", "Unknown")
    ibus_ver = f"{IBus.MAJOR_VERSION}.{IBus.MINOR_VERSION}.{IBus.MICRO_VERSION}"
    
    print_kv("Desktop Environment", desktop)
    print_kv("Session Type", session_type)
    print_kv("IBus Library Ver", ibus_ver)

    # 2. IBus Daemon 状态探针
    print_section("2. IBus Daemon 状态")
    bus = IBus.Bus()
    if not bus.is_connected():
        print(f"    {RED}[FAIL] 无法连接到 ibus-daemon D-Bus 接口，请检查服务！{RESET}")
        sys.exit(1)
    print(f"    {GREEN}[OK] 成功连接至 ibus-daemon{RESET}")

    # 使用同步包装函数安全获取
    global_engine = get_active_engine_desc(bus)
    if global_engine:
        print_kv("Active Engine", global_engine.get_name(), status_color=GREEN)
        print_kv("Active Symbol", global_engine.get_symbol() or "(None)")
        print_kv("Active IconPropKey", global_engine.get_icon_prop_key() or "(None)")
    else:
        print(f"    {YELLOW}[WARN] 当前未激活任何 IBus 全局引擎 (或异步获取超时){RESET}")

    # 3. 目标引擎配置深度探针
    target_label = "ALL" if args.all else f"'{args.filter}'"
    print_section(f"3. 引擎配置剖析 (匹配: {target_label})")
    
    engines = bus.list_engines()
    matched_engines = [
        e for e in engines 
        if args.all or (args.filter.lower() in e.get_name().lower())
    ]

    if not matched_engines:
        print(f"    {YELLOW}[WARN] 未查找到匹配的输入法引擎。{RESET}")
        print("    提示: 请确认组件 XML 已放入 component 目录并运行过 `ibus write-cache`。")
        return

    for idx, e in enumerate(matched_engines, 1):
        name = e.get_name()
        symbol = e.get_symbol()
        icon = e.get_icon()
        icon_prop_key = e.get_icon_prop_key()
        lang = e.get_language()
        longname = e.get_longname()

        print(f"\n  [{idx}] {BOLD}{name}{RESET} ({longname})")
        print_kv("Language", lang, indent=6)
        
        # Symbol 诊断
        symbol_val = f"'{symbol}'" if symbol else "(未配置 - 顶栏将无字符显示)"
        print_kv("Symbol (<symbol>)", symbol_val, indent=6, status_color=GREEN if symbol else YELLOW)
        
        # Icon 诊断
        print_kv("Icon (<icon>)", icon if icon else "(未配置)", indent=6)
        
        # IconPropKey 深度兼容性预警
        if not icon_prop_key:
            ipk_msg = f"(未设置 -> GNOME Shell 将回退到硬编码的 'InputMode')"
            ipk_color = YELLOW
        elif icon_prop_key != "InputMode" and "GNOME" in desktop.upper():
            ipk_msg = f"'{icon_prop_key}' {YELLOW}[警告: 在 GNOME 下非 'InputMode' 可能无法触发顶栏重绘]{RESET}"
            ipk_color = None
        else:
            ipk_msg = f"'{icon_prop_key}'"
            ipk_color = GREEN
            
        print_kv("IconPropKey", ipk_msg, indent=6, status_color=ipk_color)

    print("\n" + "-" * 50)

if __name__ == "__main__":
    main()