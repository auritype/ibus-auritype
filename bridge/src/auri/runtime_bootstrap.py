# SPDX-License-Identifier: GPL-3.0-only
"""Runtime 环境变量注册表与产物解析快照。

集中管理会静默改写进程行为的 env / 路径，避免 IDE 注入的
``CARGO_TARGET_DIR`` 等盖过系统 ``libauri`` 却无从排查。

生产卫生：``mode=installed`` 且无异常时默认不打路径 dump；完整快照只走
``auri-doctor --runtime`` 或显式 ``AURI_DEBUG``。不落盘到用户配置目录。
"""

from __future__ import annotations

import logging
import os
import platform
import re
import sysconfig
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Iterable, Mapping, Sequence

logger = logging.getLogger(__name__)

INSTALLED_PYTHON_ROOT = "/usr/share/auritype/python"
SYSTEM_LIB_DIR_HINT = "/usr/lib"
SYSTEM_PANEL = "/usr/libexec/auritype-panel"
SYSTEM_LEXICON_ROOT = "/usr/share/auritype/lexicons"
PANEL_ENV = "AURITYPE_PANEL"
PANEL_DISABLED = "none"
LIB_NAME = "libauri.so"
LIB_SONAME = "libauri.so.1"


class RuntimeMode(str, Enum):
    INSTALLED = "installed"
    DEV = "dev"


class EnvKind(str, Enum):
    ARTIFACT = "artifact"
    CONFIG = "config"
    DEBUG = "debug"
    DESKTOP = "desktop"
    TOOLCHAIN = "toolchain"


@dataclass(frozen=True)
class EnvVarSpec:
    name: str
    kind: EnvKind
    scope: str  # prod | dev | test | both
    summary: str
    inherited_toolchain: bool = False


# 单一注册表：新增 AURI_* / 产物相关变量时先登记再使用。
ENV_REGISTRY: tuple[EnvVarSpec, ...] = (
    EnvVarSpec(
        "AURI_CABI_LIB",
        EnvKind.ARTIFACT,
        "both",
        "一次性强制 libauri.so 路径；禁止写入 systemd drop-in / environment.d 长期固化",
    ),
    EnvVarSpec(
        "CARGO_TARGET_DIR",
        EnvKind.TOOLCHAIN,
        "dev",
        "Cargo 产物目录；installed 模式必须忽略",
        inherited_toolchain=True,
    ),
    EnvVarSpec(
        "AURITYPE_PANEL",
        EnvKind.ARTIFACT,
        "both",
        "面板可执行文件路径；none=禁用",
    ),
    EnvVarSpec(
        "AURI_LEXICON_ROOT",
        EnvKind.ARTIFACT,
        "both",
        "词典根（含 pinyin/manifest.json 发布）；空串=冒烟禁用",
    ),
    EnvVarSpec(
        "AURI_EMOJI_PATH",
        EnvKind.ARTIFACT,
        "both",
        "Emoji 运行时目录 .bin 覆盖路径；空串=显式关闭",
    ),
    EnvVarSpec(
        "AURI_CONFIG_PATH",
        EnvKind.CONFIG,
        "both",
        "用户 config.toml 覆盖路径",
    ),
    EnvVarSpec(
        "AURI_SYSTEM_CONFIG_PATH",
        EnvKind.CONFIG,
        "both",
        "系统模板 config.toml 覆盖路径",
    ),
    EnvVarSpec(
        "AURI_DEBUG",
        EnvKind.DEBUG,
        "both",
        "详细计时与 runtime 快照日志",
    ),
    EnvVarSpec(
        "AURI_ATSPI",
        EnvKind.DEBUG,
        "both",
        "AT-SPI 锚点开关",
    ),
    EnvVarSpec(
        "AURI_W0_WAIT_MS",
        EnvKind.DEBUG,
        "both",
        "W0 锚点等待预算 (ms)",
    ),
    EnvVarSpec(
        "AURI_PANEL_LOG",
        EnvKind.DEBUG,
        "both",
        "面板 stderr 日志级别",
    ),
    EnvVarSpec(
        "AURITYPE_LOCALEDIR",
        EnvKind.CONFIG,
        "both",
        "gettext locale 目录",
    ),
    EnvVarSpec(
        "AURITYPE_FONT_DIR",
        EnvKind.ARTIFACT,
        "both",
        "捆绑字体搜索目录",
    ),
)


@dataclass(frozen=True)
class PathChoice:
    path: str | None
    reason: str


@dataclass(frozen=True)
class ResolvedRuntime:
    mode: RuntimeMode
    libauri: PathChoice
    libauri_candidates: tuple[PathChoice, ...]
    panel: PathChoice
    lexicon: PathChoice
    config_path: PathChoice
    system_config_path: PathChoice
    ignored: tuple[str, ...] = ()
    anomalies: tuple[str, ...] = ()
    mutations: tuple[str, ...] = ()
    raw_relevant: Mapping[str, str] = field(default_factory=dict)

    def compact_line(self) -> str:
        ignored = ",".join(self.ignored) if self.ignored else "-"
        missing = missing_lexicon_spaces(self.lexicon.path) if self.lexicon.path else ()
        suffix = f" missing={','.join(missing)}" if missing else ""
        return (
            f"mode={self.mode.value} "
            f"lib={_short(self.libauri.path)}({self.libauri.reason}) "
            f"panel={_short(self.panel.path)}({self.panel.reason}) "
            f"lexicon={_short(self.lexicon.path)}({self.lexicon.reason}){suffix} "
            f"ignored=[{ignored}]"
        )


_SNAPSHOT: ResolvedRuntime | None = None


def reset_runtime_snapshot() -> None:
    """测试用：清除缓存快照。"""
    global _SNAPSHOT
    _SNAPSHOT = None


def auri_package_dir(anchor_file: str | None = None) -> str:
    """从包内任意文件上溯到 ``auri`` 包目录。"""
    start = Path(os.path.abspath(anchor_file or __file__))
    for parent in [start.parent, *start.parents]:
        if parent.name == "auri":
            return str(parent)
    return str(Path(__file__).resolve().parent)


def detect_mode(*, anchor_file: str | None = None) -> RuntimeMode:
    """按 auri 包落盘位置判断 installed / dev。"""
    base = auri_package_dir(anchor_file)
    # .../auri → 上一级应为 python 根（安装）或 src（开发）
    python_root = os.path.dirname(base)
    installed = os.path.abspath(INSTALLED_PYTHON_ROOT)
    if os.path.abspath(python_root) == installed:
        return RuntimeMode.INSTALLED
    if os.path.abspath(base).startswith(installed + os.sep):
        return RuntimeMode.INSTALLED
    return RuntimeMode.DEV


def _env(environ: Mapping[str, str], name: str) -> str | None:
    if name not in environ:
        return None
    return environ[name]


def _short(path: str | None, limit: int = 64) -> str:
    if path is None:
        return "-"
    if len(path) <= limit:
        return path
    return "…" + path[-(limit - 1) :]


def _is_truthy_debug(value: str | None) -> bool:
    if value is None:
        return False
    return value.strip().lower() in ("1", "true", "yes", "on")


def _multiarch_lib_candidates() -> list[PathChoice]:
    out: list[PathChoice] = []
    multiarch = sysconfig.get_config_var("MULTIARCH")
    if multiarch:
        out.append(
            PathChoice(
                os.path.join("/usr/lib", multiarch, LIB_NAME),
                "system_multiarch",
            )
        )
        out.append(
            PathChoice(
                os.path.join("/usr/lib", multiarch, LIB_SONAME),
                "system_multiarch_soname",
            )
        )
    # RPM-based 64-bit distributions (Fedora / RHEL / openSUSE) install shared libraries in /usr/lib64.
    out.append(PathChoice(f"/usr/lib64/{LIB_NAME}", "system_lib64"))
    out.append(PathChoice(f"/usr/lib64/{LIB_SONAME}", "system_lib64_soname"))
    out.append(PathChoice(f"/usr/lib/{LIB_NAME}", "system_lib"))
    out.append(PathChoice(f"/usr/lib/{LIB_SONAME}", "system_lib_soname"))
    return out


def _workspace_root_from_auri(auri_dir: str) -> str | None:
    """auri 包目录 → 仓库根（…/bridge/src/auri → repo）。"""
    # installed: /usr/share/auritype/python/auri → 无仓库根
    python_root = os.path.dirname(auri_dir)
    if os.path.abspath(python_root) == os.path.abspath(INSTALLED_PYTHON_ROOT):
        return None
    # …/bridge/src/auri → parents[3] = repo
    p = Path(auri_dir)
    try:
        if p.parents[1].name == "src" and p.parents[2].name == "bridge":
            return str(p.parents[3])
    except IndexError:
        return None
    # fallback: walk up looking for a sibling libauri checkout
    for parent in p.parents:
        if _libauri_src(str(parent)) is not None:
            return str(parent)
    return None


def _libauri_src(root: str) -> str | None:
    """LIBAURI_SRC, else sibling ../libauri."""
    override = os.environ.get("LIBAURI_SRC", "").strip()
    if override and os.path.isfile(os.path.join(override, "Cargo.toml")):
        return override
    for rel in ("../libauri",):
        candidate = os.path.normpath(os.path.join(root, rel))
        if os.path.isfile(os.path.join(candidate, "Cargo.toml")):
            return candidate
    return None


def _data_src(root: str) -> str | None:
    """AURITYPE_DATA_SRC, else sibling ../auritype-data."""
    override = os.environ.get("AURITYPE_DATA_SRC", "").strip()
    if override and os.path.isfile(os.path.join(override, "data-manifest.json")):
        return override
    candidate = os.path.normpath(os.path.join(root, "..", "auritype-data"))
    if os.path.isfile(os.path.join(candidate, "data-manifest.json")):
        return candidate
    return None


def libauri_candidates(
    *,
    mode: RuntimeMode,
    environ: Mapping[str, str],
    auri_dir: str,
) -> tuple[tuple[PathChoice, ...], tuple[str, ...]]:
    """返回 (候选列表, ignored 说明)。"""
    ignored: list[str] = []
    choices: list[PathChoice] = []

    override = _env(environ, "AURI_CABI_LIB")
    if override:
        choices.append(PathChoice(override, "AURI_CABI_LIB"))

    cargo = _env(environ, "CARGO_TARGET_DIR")
    if cargo:
        if mode is RuntimeMode.INSTALLED:
            ignored.append(f"CARGO_TARGET_DIR={cargo} (installed ignores toolchain)")
        else:
            for profile in ("debug", "release"):
                choices.append(
                    PathChoice(
                        os.path.join(cargo, profile, LIB_NAME),
                        f"CARGO_TARGET_DIR/{profile}",
                    )
                )
                choices.append(
                    PathChoice(
                        os.path.join(cargo, "c-abi", profile, LIB_NAME),
                        f"CARGO_TARGET_DIR/c-abi/{profile}",
                    )
                )

    if mode is RuntimeMode.DEV:
        root = _workspace_root_from_auri(auri_dir)
        arch = platform.machine()
        src = _libauri_src(root) if root else None
        if src:
            # libauri's Makefile writes the plain target/<profile>/ layout.
            # The triple/profile/arch variants below are kept for older build
            # trees (pre-plain-layout and packaged builds).
            triple = sysconfig.get_config_var("MULTIARCH") or f"{arch}-linux-gnu"
            for profile in ("debug", "release"):
                rel = os.path.join(src, "target", profile, LIB_NAME)
                choices.append(PathChoice(rel, f"workspace/{profile}"))
                choices.append(
                    PathChoice(
                        os.path.join(src, "target", triple, profile, LIB_NAME),
                        f"workspace/{triple}/{profile}",
                    )
                )
                choices.append(
                    PathChoice(
                        os.path.join(src, "target", profile, arch, LIB_NAME),
                        f"workspace/{profile}/{arch}",
                    )
                )

    choices.extend(_multiarch_lib_candidates())
    return tuple(choices), tuple(ignored)


def pick_existing(choices: Sequence[PathChoice]) -> PathChoice:
    for c in choices:
        if c.path and os.path.exists(c.path):
            return c
    if choices:
        return PathChoice(None, f"missing_all:{choices[0].reason}")
    return PathChoice(None, "no_candidates")


def panel_choice(
    *,
    mode: RuntimeMode,
    environ: Mapping[str, str],
    auri_dir: str,
) -> tuple[PathChoice, tuple[str, ...]]:
    ignored: list[str] = []
    override = _env(environ, PANEL_ENV)
    if override is not None:
        if override.strip().lower() == PANEL_DISABLED:
            return PathChoice(None, "AURITYPE_PANEL=none"), ()
        if override and os.path.isfile(override) and os.access(override, os.X_OK):
            return PathChoice(override, "AURITYPE_PANEL"), ()
        return PathChoice(override, "AURITYPE_PANEL(missing)"), ()

    cargo_paths: list[PathChoice] = []
    cargo = _env(environ, "CARGO_TARGET_DIR")
    if cargo:
        if mode is RuntimeMode.INSTALLED:
            ignored.append(f"CARGO_TARGET_DIR={cargo} (panel; installed ignores)")
        else:
            for profile in ("release", "debug"):
                cargo_paths.append(
                    PathChoice(
                        os.path.join(cargo, profile, "auritype-panel"),
                        f"CARGO_TARGET_DIR/{profile}/panel",
                    )
                )

    root = _workspace_root_from_auri(auri_dir)
    if root and mode is RuntimeMode.DEV:
        panel_target = Path(root) / "panel" / "target"
        for profile in ("release", "debug"):
            cargo_paths.append(
                PathChoice(
                    str(panel_target / profile / "auritype-panel"),
                    f"workspace_panel/{profile}",
                )
            )

    system = PathChoice(SYSTEM_PANEL, "system_panel")
    ordered: list[PathChoice]
    if mode is RuntimeMode.DEV:
        ordered = [*cargo_paths, system]
    else:
        ordered = [system, *cargo_paths]

    for c in ordered:
        if c.path and os.path.isfile(c.path) and os.access(c.path, os.X_OK):
            return c, tuple(ignored)
    return PathChoice(None, "panel_not_found"), tuple(ignored)


LEXICON_CODE_SPACES = ("pinyin", "wubi86", "wubi98")


def _space_present(path: str | os.PathLike[str], space: str) -> bool:
    base = os.path.join(path, space)
    return os.path.isfile(os.path.join(base, "manifest.json")) and os.path.isfile(
        os.path.join(base, "segments", "base-1.alx")
    )


def is_lexicon_root(path: str | os.PathLike[str]) -> bool:
    """True when a known AURILEX code space has manifest + segment.

    Manifest alone is not enough: a fresh auritype-data clone tracks
    manifest.json before any fetch downloads the segment, and picking such a
    root would only fail at load time. Mirrors libauri's
    `lexicon_root_valid_for`.
    """
    return any(_space_present(path, space) for space in LEXICON_CODE_SPACES)


def missing_lexicon_spaces(path: str | os.PathLike[str]) -> tuple[str, ...]:
    """Known code spaces absent from this root (for doctor / warnings)."""
    return tuple(
        space for space in LEXICON_CODE_SPACES if not _space_present(path, space)
    )


def lexicon_choice(
    *,
    environ: Mapping[str, str],
    auri_dir: str,
) -> tuple[PathChoice, tuple[str, ...]]:
    """解析词典根；不因探测结果强制写 env（由 apply_lexicon_env 负责）。"""
    mutations: list[str] = []
    if "AURI_LEXICON_ROOT" in environ:
        raw = environ["AURI_LEXICON_ROOT"]
        if raw == "":
            return PathChoice("", "AURI_LEXICON_ROOT=empty(smoke)"), ()
        return PathChoice(raw, "AURI_LEXICON_ROOT"), ()

    root = _workspace_root_from_auri(auri_dir)
    src = _libauri_src(root) if root else None
    if src:
        dev = os.path.join(src, "data", "lexicons")
        if is_lexicon_root(dev):
            return PathChoice(dev, "workspace_lexicons"), tuple(mutations)
    if root:
        data_src = _data_src(root)
        if data_src:
            sibling = os.path.join(data_src, "lexicons")
            if is_lexicon_root(sibling):
                return PathChoice(sibling, "sibling_auritype_data_lexicons"), tuple(
                    mutations
                )
    if is_lexicon_root(SYSTEM_LEXICON_ROOT):
        return PathChoice(SYSTEM_LEXICON_ROOT, "system_lexicons"), tuple(mutations)
    return PathChoice(None, "lexicon_unresolved"), tuple(mutations)


def config_choices(environ: Mapping[str, str]) -> tuple[PathChoice, PathChoice]:
    user = _env(environ, "AURI_CONFIG_PATH")
    if user:
        user_c = PathChoice(user, "AURI_CONFIG_PATH")
    else:
        xdg = _env(environ, "XDG_CONFIG_HOME")
        if xdg:
            user_c = PathChoice(
                str(Path(xdg) / "auritype" / "config.toml"),
                "XDG_CONFIG_HOME",
            )
        else:
            home = _env(environ, "HOME") or str(Path.home())
            user_c = PathChoice(
                str(Path(home) / ".config" / "auritype" / "config.toml"),
                "default_user_config",
            )

    sys_override = _env(environ, "AURI_SYSTEM_CONFIG_PATH")
    if sys_override:
        sys_c = PathChoice(sys_override, "AURI_SYSTEM_CONFIG_PATH")
    else:
        sys_c = PathChoice(
            "/usr/share/auritype/config/config.toml",
            "system_config",
        )
    return user_c, sys_c


def _collect_raw(environ: Mapping[str, str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for spec in ENV_REGISTRY:
        if spec.name in environ:
            val = environ[spec.name]
            if len(val) > 200:
                val = val[:197] + "…"
            out[spec.name] = val
    return out


def _persisted_override_is_stale(name: str, value: str) -> bool:
    """True when a drop-in value is a long-lived *non-default* artifact override."""
    v = value.strip().strip("\"'")
    if name == "AURI_CABI_LIB":
        return bool(v)  # any persisted path; daily path is make reload
    if name == "AURITYPE_PANEL":
        return bool(v) and v.lower() != PANEL_DISABLED and v != SYSTEM_PANEL
    if name == "AURI_LEXICON_ROOT":
        return v not in ("", SYSTEM_LEXICON_ROOT)
    return False


def persisted_artifact_env_dropins(
    home: str | Path | None = None,
) -> tuple[str, ...]:
    """User unit / environment.d files that bake in non-default artifact overrides.

    Daily path is ``make -C ../libauri reload`` (or a one-shot shell export). Long-lived
    ``AURI_CABI_LIB=…/target/…/libauri.so`` drop-ins keep a stale cargo ``.so`` after
    deb/lexicon upgrades. Pointing at the system panel/lexicon path is ignored.
    """
    root = Path(home) if home is not None else Path.home()
    hits: list[str] = []
    roots = (
        root / ".config" / "systemd" / "user",
        root / ".config" / "environment.d",
    )
    # Environment=NAME=value | NAME=value | Environment="NAME=value"
    pat = re.compile(
        r"(?:^|\s)(?:Environment=)?(AURI_CABI_LIB|AURITYPE_PANEL|AURI_LEXICON_ROOT)=(.*)$",
        re.MULTILINE,
    )
    for base in roots:
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*.conf")):
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for m in pat.finditer(text):
                name, raw = m.group(1), m.group(2)
                if _persisted_override_is_stale(name, raw):
                    hits.append(f"{path}:{name}")
                    break
    return tuple(hits)


def _anomalies(
    *,
    mode: RuntimeMode,
    environ: Mapping[str, str],
    ignored: Sequence[str],
    lib: PathChoice,
    panel: PathChoice,
    lexicon: PathChoice,
) -> tuple[str, ...]:
    notes: list[str] = []
    if any(s.startswith("CARGO_TARGET_DIR=") for s in ignored):
        notes.append("toolchain_CARGO_TARGET_DIR_ignored")
    if mode is RuntimeMode.INSTALLED:
        if _env(environ, "AURI_CABI_LIB"):
            notes.append("installed_AURI_CABI_LIB_override")
        panel_ov = _env(environ, PANEL_ENV)
        if panel_ov and panel_ov.strip().lower() != PANEL_DISABLED:
            if panel_ov != SYSTEM_PANEL:
                notes.append("installed_AURITYPE_PANEL_override")
        lex = _env(environ, "AURI_LEXICON_ROOT")
        if lex is not None and lex not in ("", SYSTEM_LEXICON_ROOT):
            notes.append("installed_AURI_LEXICON_ROOT_override")
        if _is_truthy_debug(_env(environ, "AURI_DEBUG")):
            notes.append("installed_AURI_DEBUG_on")
        if (
            lib.path
            and SYSTEM_LIB_DIR_HINT not in lib.path
            and lib.reason != "AURI_CABI_LIB"
        ):
            # 非 /usr/lib* 却非显式 override：少见，记一笔
            if not lib.path.startswith("/usr/lib"):
                notes.append("installed_lib_not_under_usr_lib")
    if persisted_artifact_env_dropins():
        notes.append("persisted_artifact_env_dropin")
    _ = panel, lexicon  # reserved for future anomaly rules
    return tuple(notes)


def resolve_runtime(
    *,
    environ: Mapping[str, str] | None = None,
    anchor_file: str | None = None,
    apply_lexicon_env: bool = False,
) -> ResolvedRuntime:
    """解析一次产物/配置身份；可选把探测到的 lexicon 写回 env。"""
    env = os.environ if environ is None else environ
    auri_dir = auri_package_dir(anchor_file or __file__)
    mode = detect_mode(anchor_file=anchor_file or __file__)

    lib_cands, ignored_lib = libauri_candidates(
        mode=mode, environ=env, auri_dir=auri_dir
    )
    lib = pick_existing(lib_cands)
    panel, ignored_panel = panel_choice(mode=mode, environ=env, auri_dir=auri_dir)
    lexicon, mut_lex = lexicon_choice(environ=env, auri_dir=auri_dir)
    config_path, system_config_path = config_choices(env)

    ignored = tuple([*ignored_lib, *ignored_panel])
    mutations: list[str] = list(mut_lex)

    if apply_lexicon_env and lexicon.path and "AURI_LEXICON_ROOT" not in env:
        # 仅 setdefault，供后续 Rust/C-ABI 读取；记入 mutations
        if environ is None:
            os.environ.setdefault("AURI_LEXICON_ROOT", lexicon.path)
        mutations.append(
            f"setdefault AURI_LEXICON_ROOT={lexicon.path} ({lexicon.reason})"
        )

    anomalies = _anomalies(
        mode=mode,
        environ=env,
        ignored=ignored,
        lib=lib,
        panel=panel,
        lexicon=lexicon,
    )

    return ResolvedRuntime(
        mode=mode,
        libauri=lib,
        libauri_candidates=lib_cands,
        panel=panel,
        lexicon=lexicon,
        config_path=config_path,
        system_config_path=system_config_path,
        ignored=ignored,
        anomalies=anomalies,
        mutations=tuple(mutations),
        raw_relevant=_collect_raw(env),
    )


def get_runtime(
    *,
    refresh: bool = False,
    environ: Mapping[str, str] | None = None,
    anchor_file: str | None = None,
    apply_lexicon_env: bool = True,
) -> ResolvedRuntime:
    global _SNAPSHOT
    if _SNAPSHOT is not None and not refresh and environ is None:
        return _SNAPSHOT
    snap = resolve_runtime(
        environ=environ,
        anchor_file=anchor_file,
        apply_lexicon_env=apply_lexicon_env,
    )
    if environ is None:
        _SNAPSHOT = snap
    return snap


def log_runtime_bootstrap(
    snap: ResolvedRuntime | None = None,
    *,
    log: logging.Logger | None = None,
) -> None:
    """按生产卫生规则输出可观测信息（默认不刷路径小说）。"""
    lg = log or logger
    snap = snap or get_runtime()
    debug_on = _is_truthy_debug(os.environ.get("AURI_DEBUG"))

    if debug_on:
        lg.info("auri.runtime(debug): %s", snap.compact_line())
        if snap.anomalies:
            lg.info("auri.runtime anomalies: %s", ",".join(snap.anomalies))
        if snap.ignored:
            lg.info("auri.runtime ignored: %s", "; ".join(snap.ignored))
        if snap.raw_relevant:
            lg.info("auri.runtime env: %s", snap.raw_relevant)
        return

    if snap.mode is RuntimeMode.DEV:
        lg.info("auri.runtime: %s", snap.compact_line())
        return

    # installed：安静成功；仅异常 WARN 一条并指向 doctor
    if snap.anomalies:
        hint = "run `auri-doctor --runtime` for details"
        if "persisted_artifact_env_dropin" in snap.anomalies:
            hint = (
                "remove systemd/environment.d drop-ins that set AURI_CABI_LIB "
                "(use `make -C ../libauri reload` instead); " + hint
            )
        lg.warning(
            "auri.runtime: anomalies=%s — %s",
            ",".join(snap.anomalies),
            hint,
        )
        return
    lg.debug("auri.runtime: ok mode=installed")


def format_runtime_report(
    snap: ResolvedRuntime | None = None, *, full: bool = True
) -> str:
    """doctor / 排障用文本。``full=False`` 时仅一行摘要。"""
    snap = snap or get_runtime(apply_lexicon_env=False)
    if not full:
        flag = "!" if snap.anomalies else "✓"
        return (
            f"[{flag}] Runtime: mode={snap.mode.value} "
            f"lib={_short(snap.libauri.path, 48)} "
            f"anomalies={','.join(snap.anomalies) or '-'}"
        )

    lines = [
        f"[Runtime] mode={snap.mode.value}",
        f"  libauri: {snap.libauri.path or '(missing)'} ({snap.libauri.reason})",
        f"  panel:   {snap.panel.path or '(none)'} ({snap.panel.reason})",
        f"  lexicon: {snap.lexicon.path or '(unresolved)'} ({snap.lexicon.reason})",
        f"  config:  {snap.config_path.path} ({snap.config_path.reason})",
        f"  system:  {snap.system_config_path.path} ({snap.system_config_path.reason})",
    ]
    if snap.ignored:
        lines.append("  ignored:")
        for item in snap.ignored:
            lines.append(f"    - {item}")
    if snap.anomalies:
        lines.append("  anomalies:")
        for item in snap.anomalies:
            lines.append(f"    - {item}")
        if "persisted_artifact_env_dropin" in snap.anomalies:
            lines.append(
                "  persisted artifact env (forbidden; use `make -C ../libauri reload`):"
            )
            for hit in persisted_artifact_env_dropins():
                lines.append(f"    - {hit}")
    if snap.mutations:
        lines.append("  mutations:")
        for item in snap.mutations:
            lines.append(f"    - {item}")
    if snap.raw_relevant:
        lines.append("  env (registered, set):")
        for k, v in sorted(snap.raw_relevant.items()):
            lines.append(f"    - {k}={v}")
    if full and snap.libauri_candidates:
        lines.append("  lib candidates:")
        for c in snap.libauri_candidates:
            mark = "*" if c.path == snap.libauri.path else " "
            lines.append(f"   {mark} {c.path} ({c.reason})")
    return "\n".join(lines)


def registry_by_name() -> dict[str, EnvVarSpec]:
    return {s.name: s for s in ENV_REGISTRY}


def iter_set_registered(
    environ: Mapping[str, str] | None = None,
) -> Iterable[tuple[EnvVarSpec, str]]:
    env = os.environ if environ is None else environ
    for spec in ENV_REGISTRY:
        if spec.name in env:
            yield spec, env[spec.name]
