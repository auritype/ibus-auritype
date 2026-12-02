#!/usr/bin/env python3
"""CT-STALE 诊断探针：高可见性检查 IBus 按键路由是否到达引擎。"""

import os
import sys
import time

import gi

gi.require_version("IBus", "1.0")
gi.require_version("GObject", "2.0")
from gi.repository import GLib, IBus

IME = "auritype"
ENG_LOG = (
    os.environ.get("XDG_STATE_HOME", os.path.expanduser("~/.local/state"))
    + f"/{IME}-{os.getuid()}.log"
)


def pump(n=30):
    ctx = GLib.MainContext.default()
    for _ in range(n):
        ctx.iteration(False)


def main():
    IBus.init()
    bus = IBus.Bus()
    print("connected:", bus.is_connected(), flush=True)

    base = (
        sum(1 for _ in open(ENG_LOG, encoding="utf-8"))
        if os.path.exists(ENG_LOG)
        else 0
    )
    print("engine log base line:", base, flush=True)

    print("set_global_engine:", flush=True)
    r = bus.set_global_engine(IME)
    print("  ->", r, flush=True)
    pump()

    ctx = bus.create_input_context("diag-probe")
    print("created ctx:", ctx, flush=True)
    try:
        caps = (
            IBus.Capabilite.PREEDIT_TEXT
            | IBus.Capabilite.SURROUNDING_TEXT
            | IBus.Capabilite.FOCUS
        )
        print("set_capabilities ->", ctx.set_capabilities(caps), flush=True)
    except Exception as e:
        print("set_capabilities EXC:", e, flush=True)

    try:
        print("set_engine ->", ctx.set_engine(IME), flush=True)
    except Exception as e:
        print("set_engine EXC:", e, flush=True)
    pump()

    try:
        print("get_engine ->", ctx.get_engine(), flush=True)
    except Exception as e:
        print("get_engine EXC:", e, flush=True)

    print("focus_in:", flush=True)
    try:
        ctx.focus_in()
        print("  ok", flush=True)
    except Exception as e:
        print("  EXC:", e, flush=True)
    pump()

    for name, kv in [("n", 0x6E), ("F5", 0xFFC2)]:
        try:
            ret = ctx.process_key_event(kv, 0, 0)
            print(f"process_key_event {name} (0x{kv:x}) -> {ret}", flush=True)
        except Exception as e:
            print(f"process_key_event {name} EXC: {e}", flush=True)
        pump()

    time.sleep(1)
    with open(ENG_LOG, encoding="utf-8") as f:
        lines = f.readlines()
    print("--- engine log new lines ---", flush=True)
    print("".join(lines[base:]), flush=True)

    ctx.focus_out()
    pump()
    ctx.destroy()
    pump()
    return 0


if __name__ == "__main__":
    sys.exit(main())
