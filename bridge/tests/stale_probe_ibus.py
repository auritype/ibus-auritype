#!/usr/bin/env python3
"""CT-STALE 纯 IBus D-Bus 探针 —— 不经 GTK/X11，直接驱动真实 daemon + 真实引擎。

为什么不用 GTK 客户端 + xdotool：
    该环境为 Wayland 会话 + XWayland，xdotool 注入的合成按键带异常修饰位，
    不经过 GtkIMContextIBus 的按键路由（rime 对照实验证明系统级问题）。
    本探针用 IBus.InputContext（与 GtkIMContextIBus 完全相同的 D-Bus 协议路径）
    直接把按键送进真实 daemon -> 真实引擎，获得 E-OBSERVED 证据。

用法：  python3 stale_probe_ibus.py
断言数据源：引擎日志 ~/.local/state/auritype-<uid>.log（CT-STALE 钩子输出）
"""

import os
import re
import sys
import time

import gi

gi.require_version("IBus", "1.0")
gi.require_version("GObject", "2.0")
from gi.repository import GLib, IBus

IME = "auritype"
# GDK/X11 keysym：F5=0xffc2 F6=0xffc3 F7=0xffc4 F8=0xffc5
KEY_F5, KEY_F6, KEY_F7, KEY_F8 = 0xFFC2, 0xFFC3, 0xFFC4, 0xFFC5
LETTERS = {"n": 0x6E, "i": 0x69, "h": 0x68, "a": 0x61, "o": 0x6F, "s": 0x73, "z": 0x7A}

ENG_LOG = (
    os.environ.get("XDG_STATE_HOME", os.path.expanduser("~/.local/state"))
    + f"/{IME}-{os.getuid()}.log"
)
if not os.path.exists(ENG_LOG):
    ENG_LOG = f"/tmp/{IME}-{os.getuid()}.log"

pass_n = fail_n = 0


def check(name, ok, extra=""):
    global pass_n, fail_n
    tag = "PASS" if ok else "FAIL"
    if ok:
        pass_n += 1
    else:
        fail_n += 1
    print(f"{tag}  {name}  {extra}", flush=True)


def log_tail_lines(start_line):
    try:
        with open(ENG_LOG, encoding="utf-8") as f:
            lines = f.readlines()
        return "".join(lines[start_line:])
    except Exception:
        return ""


def log_has(pattern, start_line, timeout=6):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if pattern in log_tail_lines(start_line):
            return True
        time.sleep(0.5)
    return False


def _read_epochs(pattern, start_line):
    """从引擎日志新增行解析所有匹配行里的 (session_uid, ctx_gen, comp_gen, seq)。"""
    out = []
    for m in re.finditer(
        pattern + r"\((\d+),(\d+),(\d+),(\d+)\)", log_tail_lines(start_line)
    ):
        out.append((int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4))))
    return out


def _read_ctx_gen(pattern, start_line):
    ep = _read_epochs(pattern, start_line)
    return ep[-1][1] if ep else None


def _read_sids(pattern, start_line):
    return [e[0] for e in _read_epochs(pattern, start_line)]


def pump(n=20):
    ctx = GLib.MainContext.default()
    for _ in range(n):
        ctx.iteration(False)


def mk_ctx(bus, name):
    """创建并绑定 auritype 的输入上下文。
    关键：必须 set_capabilities（PREEDIT_TEXT|FOCUS...），否则 daemon 不路由按键。"""
    ctx = bus.create_input_context(name)
    caps = (
        IBus.Capabilite.PREEDIT_TEXT
        | IBus.Capabilite.FOCUS
        | IBus.Capabilite.SURROUNDING_TEXT
    )
    ctx.set_capabilities(caps)
    ctx.set_engine(IME)
    pump()
    return ctx


def type_text(ctx, text):
    for ch in text:
        kv = LETTERS.get(ch.lower(), ord(ch.lower()))
        ctx.process_key_event(kv, 0, 0)
        pump()


def main():
    print("== CT-STALE IBus D-Bus probe ==", flush=True)
    IBus.init()
    bus = IBus.Bus()
    if not bus.is_connected():
        print("FAIL  cannot connect to ibus-daemon", flush=True)
        return 1

    # ---- S1 上下文隔离：IBus 对同一客户端复用同一引擎实例（证据见引擎日志，A/B 同 sid）
    #     焦点切换由 auri_e_focus 递增 context_generation 区分 => 断言切换后 context_generation 递增
    bus.set_global_engine(IME)  # 全局默认切到 auritype
    ctx_a = mk_ctx(bus, "stale-probe-A")
    ctx_b = mk_ctx(bus, "stale-probe-B")

    s1_base = (
        sum(1 for _ in open(ENG_LOG, encoding="utf-8"))
        if os.path.exists(ENG_LOG)
        else 0
    )
    ctx_a.focus_in()
    pump()
    type_text(ctx_a, "ni")
    ctx_a.process_key_event(KEY_F8, 0, 0)
    pump()  # 读 A 焦点下的 epoch
    ok = log_has("CT-STALE F8 current epoch=", s1_base)
    gen_a = _read_ctx_gen("CT-STALE F8 current epoch=", s1_base)
    print(f"S1: A context_generation={gen_a}", flush=True)

    ctx_a.focus_out()
    pump()
    ctx_b.focus_in()
    pump()  # 焦点切到 B => auri_e_focus 递增 context_generation
    type_text(ctx_b, "hi")
    ctx_b.process_key_event(KEY_F8, 0, 0)
    pump()  # 读 B 焦点下的 epoch
    gen_b = _read_ctx_gen("CT-STALE F8 current epoch=", s1_base)
    print(f"S1: B context_generation={gen_b}", flush=True)

    check(
        "S1 焦点切换递增 context_generation（上下文隔离）",
        gen_a is not None and gen_b is not None and gen_b > gen_a,
        f"(A ctxgen={gen_a} -> B ctxgen={gen_b})",
    )
    _sids = _read_sids("CT-STALE F8 current epoch=", s1_base)
    check(
        "S1 A/B 共享同一引擎会话（sid 相同）",
        len(_sids) == 2 and _sids[0] == _sids[1],
        f"(IBus 同客户端复用引擎实例, sid={_sids})",
    )

    # ---- S2 陈旧 ACK 拒绝：F5 快照 -> 继续输入 -> F6 应 -9 -> F7 应 0 ----
    s2_base = (
        sum(1 for _ in open(ENG_LOG, encoding="utf-8"))
        if os.path.exists(ENG_LOG)
        else 0
    )
    ctx_a.focus_in()
    pump()
    type_text(ctx_a, "nihao")  # 组合代次递增
    ctx_a.process_key_event(KEY_F5, 0, 0)
    pump()  # 快照
    type_text(ctx_a, "shi")  # 继续输入 => 组合代次再增 => 快照变陈旧
    ctx_a.process_key_event(KEY_F6, 0, 0)
    pump()  # 陈旧 ACK
    ok = log_has("CT-STALE F6 stale-ack -> -9", s2_base)
    check("S2 陈旧 ACK 被拒 (IME_ERR_STALE=-9)", ok, "(看引擎日志 F6 行)")
    ctx_a.process_key_event(KEY_F7, 0, 0)
    pump()  # 当前 ACK
    ok = log_has("CT-STALE F7 current-ack -> 0", s2_base)
    check("S2 当前 ACK 接受 (=0)", ok, "(看引擎日志 F7 行)")

    # ---- S3 引擎重启：kill 后重新 focus，IBus 重拉引擎 ----
    s3_base = (
        sum(1 for _ in open(ENG_LOG, encoding="utf-8"))
        if os.path.exists(ENG_LOG)
        else 0
    )
    old_pid = None
    for line in os.popen("pgrep -f 'src/main.py'").read().split():
        old_pid = line
    print(f"S3: killing engine pid={old_pid}", flush=True)
    os.system("pkill -f 'src/main.py'")
    time.sleep(2)
    # 重新聚焦触发 IBus 重拉引擎（新输入上下文强制）
    ctx_b.focus_out()
    pump()
    ctx_b.focus_in()
    pump()
    time.sleep(2)
    new_pids = os.popen("pgrep -f 'src/main.py'").read().split()
    new_sids = ""
    for m in __import__("re").finditer(
        r"session created: sid=(\d+)", log_tail_lines(s3_base)
    ):
        new_sids += m.group(1) + " "
    ok = bool(new_pids) and (old_pid not in new_pids)
    check(
        "S3 引擎进程已重启",
        ok,
        f"(old={old_pid} new={new_pids} sids=[{new_sids.strip()}])",
    )

    # 清理
    ctx_a.focus_out()
    pump()
    ctx_b.destroy()
    ctx_a.destroy()
    pump()

    print(f"== CT-STALE probe end: PASS={pass_n} FAIL={fail_n} ==", flush=True)
    print(f"engine log: {ENG_LOG}", flush=True)
    return 1 if fail_n else 0


if __name__ == "__main__":
    sys.exit(main())
