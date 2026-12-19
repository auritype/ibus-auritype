"""Wayland 会话上的 XIM 补偿。

GNOME 在 Wayland 下不拉起 ``ibus-x11``。Java/AWT（IDEA）只认 ``XMODIFIERS=@im=ibus``，
因此要有独立进程守住 ``_XIM_SERVERS``。同步模式只注入给 ``ibus-x11``：
这个二进制自己读 ``IBUS_ENABLE_SYNC_MODE``。``--kill-daemon`` 的含义是
本进程退出时杀掉 ibus-daemon，这里不使用。
"""

from __future__ import annotations

import ctypes
import logging
import os
import subprocess
from pathlib import Path

logger = logging.getLogger(__name__)

# XMODIFIERS=@im=ibus 对应的 Selection。部分旧服务还会占 _XIM_SERVERS。
XIM_SERVERS = "@server=ibus"
LEGACY_XIM_SERVERS = "_XIM_SERVERS"
SYNC_ENV = "IBUS_ENABLE_SYNC_MODE"
IBUS_X11_CANDIDATES = ("/usr/libexec/ibus-x11", "/usr/lib/ibus/ibus-x11")
POLL_S = 5.0


class _InternAtomReply(ctypes.Structure):
    _fields_ = (
        ("response_type", ctypes.c_uint8),
        ("pad0", ctypes.c_uint8),
        ("sequence", ctypes.c_uint16),
        ("length", ctypes.c_uint32),
        ("atom", ctypes.c_uint32),
    )


class _SelectionOwnerReply(ctypes.Structure):
    _fields_ = (
        ("response_type", ctypes.c_uint8),
        ("pad0", ctypes.c_uint8),
        ("sequence", ctypes.c_uint16),
        ("length", ctypes.c_uint32),
        ("owner", ctypes.c_uint32),
    )


def ibus_x11_path() -> str | None:
    for path in IBUS_X11_CANDIDATES:
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return None


def child_argv(path: str) -> list[str]:
    """只启动桥本身。不带 ``--kill-daemon``。"""
    return [path]


def child_env(base: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ if base is None else base)
    env[SYNC_ENV] = "1"
    return env


def ibus_daemon_running() -> bool:
    """argv[0] 的文件名是 ibus-daemon。不匹配命令行里偶然出现的字符串。"""
    proc = Path("/proc")
    try:
        entries = list(proc.iterdir())
    except OSError:
        return False
    for entry in entries:
        if not entry.name.isdigit():
            continue
        try:
            raw = (entry / "cmdline").read_bytes()
        except OSError:
            continue
        if not raw:
            continue
        argv0 = raw.split(b"\0", 1)[0].decode("utf-8", "replace")
        if Path(argv0).name == "ibus-daemon":
            return True
    return False


def server_selection_atom(xmodifiers: str | None) -> str:
    """``@im=name`` → ``@server=name``。缺省 name 为 ibus。"""
    name = "ibus"
    for part in (xmodifiers or "").split(","):
        item = part.strip()
        if item.startswith("@im="):
            name = item[4:].strip() or "ibus"
            break
    return f"@server={name}"


def _load_xcb():
    try:
        return ctypes.CDLL("libxcb.so.1")
    except OSError:
        logger.warning("libxcb.so.1 unavailable; cannot probe %s", XIM_SERVERS)
        return None


def selection_owner(display: str, xmodifiers: str | None = None) -> int | None:
    """XIM Selection Owner。

    Java 查找 ``XMODIFIERS`` 里 ``@im=`` 对应的 ``@server=`` Selection。
    ``0`` 表示无人占用。连接失败返回 ``None``（调用方继续等，不退出）。
    """
    lib = _load_xcb()
    if lib is None or not display:
        return None
    if xmodifiers is None:
        xmodifiers = os.environ.get("XMODIFIERS")
    libc = ctypes.CDLL(None)
    lib.xcb_connect.argtypes = [ctypes.c_char_p, ctypes.POINTER(ctypes.c_int)]
    lib.xcb_connect.restype = ctypes.c_void_p
    lib.xcb_connection_has_error.argtypes = [ctypes.c_void_p]
    lib.xcb_connection_has_error.restype = ctypes.c_int
    lib.xcb_disconnect.argtypes = [ctypes.c_void_p]
    lib.xcb_intern_atom.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint8,
        ctypes.c_uint16,
        ctypes.c_char_p,
    ]
    lib.xcb_intern_atom.restype = ctypes.c_uint
    lib.xcb_intern_atom_reply.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint,
        ctypes.c_void_p,
    ]
    lib.xcb_intern_atom_reply.restype = ctypes.POINTER(_InternAtomReply)
    lib.xcb_get_selection_owner.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    lib.xcb_get_selection_owner.restype = ctypes.c_uint
    lib.xcb_get_selection_owner_reply.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint,
        ctypes.c_void_p,
    ]
    lib.xcb_get_selection_owner_reply.restype = ctypes.POINTER(_SelectionOwnerReply)
    libc.free.argtypes = [ctypes.c_void_p]

    screen = ctypes.c_int(0)
    conn = lib.xcb_connect(display.encode("utf-8"), ctypes.byref(screen))
    if not conn or lib.xcb_connection_has_error(conn):
        if conn:
            lib.xcb_disconnect(conn)
        logger.warning("X connection to %s failed", display)
        return None

    def owner_of(selection: str) -> int:
        encoded = selection.encode("ascii")
        cookie = lib.xcb_intern_atom(conn, 1, len(encoded), encoded)
        atom_reply = lib.xcb_intern_atom_reply(conn, cookie, None)
        if not atom_reply:
            return 0
        atom = int(atom_reply.contents.atom)
        libc.free(ctypes.cast(atom_reply, ctypes.c_void_p))
        if atom == 0:
            return 0
        owner_cookie = lib.xcb_get_selection_owner(conn, atom)
        owner_reply = lib.xcb_get_selection_owner_reply(conn, owner_cookie, None)
        owner = 0
        if owner_reply:
            owner = int(owner_reply.contents.owner)
            libc.free(ctypes.cast(owner_reply, ctypes.c_void_p))
        return owner

    names = [server_selection_atom(xmodifiers), LEGACY_XIM_SERVERS]
    owner = 0
    for selection in names:
        owner = owner_of(selection)
        if owner:
            break
    lib.xcb_disconnect(conn)
    return owner


def decide(
    display: str | None, owner: int | None, daemon_up: bool, x11_path: str | None
) -> str:
    """一次健康检查的动作：``exit`` / ``wait`` / ``spawn``。"""
    if not display:
        return "exit"
    if x11_path is None or owner is None or owner != 0 or not daemon_up:
        return "wait"
    return "spawn"


def publish_im_modules(env: dict[str, str] | None = None) -> None:
    """把输入模块变量和同步模式送进正在运行的 systemd 用户会话。

    按键返回路径不再做窗口探测，同步模式可以给 GTK 与 Java 共用。
    """
    base = dict(os.environ if env is None else env)
    base.setdefault("XMODIFIERS", "@im=ibus")
    base.setdefault("GTK_IM_MODULE", "ibus")
    base.setdefault("QT_IM_MODULE", "ibus")
    base[SYNC_ENV] = "1"
    # systemctl 按 PATH 解析
    cmd = [
        "systemctl",
        "--user",
        "import-environment",
        "XMODIFIERS",
        "GTK_IM_MODULE",
        "QT_IM_MODULE",
        SYNC_ENV,
    ]
    try:
        subprocess.run(
            cmd,
            env=base,
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        logger.warning("systemctl --user import-environment failed", exc_info=True)


def spawn_and_wait(path: str, env: dict[str, str] | None = None) -> int:
    argv = child_argv(path)
    logger.info("starting %s with %s=1", " ".join(argv), SYNC_ENV)
    try:
        proc = subprocess.Popen(argv, env=child_env(env))
    except OSError:
        logger.exception("failed to start %s", path)
        return 127
    return proc.wait()


def supervise(
    *,
    sleep,
    display: str | None = None,
    probe=selection_owner,
    daemon_up=ibus_daemon_running,
    x11_path: str | None = None,
    spawn=spawn_and_wait,
    publish=publish_im_modules,
    poll_s: float = POLL_S,
) -> int:
    """守住 XIM。没有 ``DISPLAY`` 时记日志并以 0 退出，避免 systemd 空转重拉。"""
    if display is None:
        display = os.environ.get("DISPLAY") or ""
    if x11_path is None:
        x11_path = ibus_x11_path()
    if not display:
        logger.error("DISPLAY is unset; Java/XIM bridge not started")
        return 0
    publish()
    backoff = 1.0
    while True:
        owner = probe(display) if x11_path else None
        action = decide(display, owner, daemon_up(), x11_path)
        if action == "exit":
            return 0
        if action == "wait":
            if x11_path is None:
                logger.error("ibus-x11 not installed")
            elif owner is None:
                logger.info("XIM probe pending on %s", display)
            elif owner != 0:
                logger.debug("%s owner=%s", XIM_SERVERS, owner)
            else:
                logger.info("ibus-daemon not running; XIM bridge waits")
            sleep(poll_s)
            backoff = 1.0
            continue
        code = spawn(x11_path)
        logger.info("ibus-x11 exited %s", code)
        sleep(backoff)
        backoff = min(backoff * 2, 30.0)
