#!/usr/bin/env python3
"""CT-STALE 真机测试客户端：双窗口（A / B），用于验证 IBus 陈旧结果拒绝。

运行：  python3 stale_test_client.py
行为：
    - 打开两个 GTK 窗口 A 和 B，各含一个输入框。
    - 焦点变化与输入内容变化打印到 stdout（供断言与记录）。
    - 按 'q'（聚焦窗口内）退出。
"""

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, GLib, Gtk


def make_window(title: str, tag: str):
    win = Gtk.Window(title=title)
    win.set_default_size(360, 120)
    win.set_position(Gtk.WindowPosition.CENTER)
    entry = Gtk.Entry()
    entry.set_placeholder_text(f"{tag} input (IME active)")
    win.add(entry)

    def on_focus_in(w, _ev):
        print(f"[{tag}] FOCUS_IN", flush=True)

    def on_focus_out(w, _ev):
        print(f"[{tag}] FOCUS_OUT", flush=True)

    def on_changed(e):
        print(f"[{tag}] BUFFER={e.get_text()!r}", flush=True)

    def on_key(w, ev):
        # CT-STALE 诊断：打印每个到达 GTK 的按键 keyval（区分“注入失败”vs“IBus 路由失败”）
        print(f"[{tag}] KEY keyval=0x{ev.keyval:x} state=0x{ev.state:x}", flush=True)
        if ev.keyval in (Gdk.KEY_q, Gdk.KEY_Q):
            Gtk.main_quit()
        return False

    win.connect("focus-in-event", on_focus_in)
    win.connect("focus-out-event", on_focus_out)
    entry.connect("changed", on_changed)
    entry.connect("key-press-event", on_key)
    win.show_all()
    return win


def main():
    # win_a = make_window("Stale Test - Window A", "A")
    win_b = make_window("Stale Test - Window B", "B")
    # 让 B 在 A 之后出现并初始聚焦 B，便于脚本用 wmctrl 切换焦点
    GLib.timeout_add(200, lambda: (win_b.present(), False)[1])
    print("CT-STALE client ready: windows A and B", flush=True)
    Gtk.main()


if __name__ == "__main__":
    main()
