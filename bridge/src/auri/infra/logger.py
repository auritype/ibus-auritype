"""
Desktop-grade asynchronous logging.

Public API:
    LogConfig
    setup_logger()
    get_logger()
    shutdown_logger()

Design goals:
    - Cross-platform log directory resolution (XDG / macOS / Windows)
    - Asynchronous logging through QueueHandler / QueueListener
    - Compatible with Python 3.11+ (Debian 12+)
    - Safe POSIX file permissions (0700 dir, 0600 file) for default log dir
    - Graceful fallback to per-process temporary log
    - Thread-safe one-time initialization
    - Log rotation and old-log cleanup
    - No destructive modification of existing root/third-party handlers

Important:
    This module intentionally does NOT guarantee POSIX-equivalent file ACL
    semantics on Windows. Windows file security is ACL-based and is not fully
    expressible through os.chmod().
"""

from __future__ import annotations

import atexit
import getpass
import glob
import logging
import logging.handlers
import os
import platform
import queue
import stat
import sys
import tempfile
import threading
import time
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

# =============================================================================
# Public configuration
# =============================================================================


@dataclass(frozen=True, slots=True)
class LogConfig:
    """
    Public logging configuration.

    Queueing, rotation, fallback behavior, and security policy remain
    implementation details.
    """

    name: str = "app"

    # None means: DEBUG when AURI_DEBUG is set, else INFO.
    level: int | None = None

    # None means platform-specific default log directory.
    #
    # If explicitly provided, this module will not force POSIX 0700/0600
    # permissions on the target directory/file.
    log_dir: Path | str | None = None

    console: bool = True

    # Main log rotation.
    max_bytes: int = 5 * 1024 * 1024
    backup_count: int = 3

    # Fallback per-process temporary log rotation.
    fallback_max_bytes: int = 1 * 1024 * 1024
    fallback_backup_count: int = 1

    # Startup cleanup.
    clean_old_logs: bool = True
    max_log_files: int = 20
    log_age_days: int = 30


# =============================================================================
# Internal global state
# =============================================================================


_INIT_LOCK = threading.Lock()

_LOGGER_INITIALIZED = False

_QUEUE_LISTENER: logging.handlers.QueueListener | None = None
_QUEUE_HANDLER: logging.handlers.QueueHandler | None = None
_LOG_QUEUE: queue.Queue[logging.LogRecord] | None = None


# =============================================================================
# Identity helpers
# =============================================================================


def _get_uid() -> int:
    """Return POSIX UID, or 0 on non-POSIX systems."""
    try:
        return os.getuid()
    except AttributeError:
        return 0


def _get_pid() -> int:
    """Return the current process ID."""
    return os.getpid()


# =============================================================================
# Configuration helpers
# =============================================================================


def _resolve_level(level: int | None) -> int:
    """Resolve the effective logging level."""
    if level is not None:
        return level

    return logging.DEBUG if os.environ.get("AURI_DEBUG") else logging.INFO


def _validate_config(config: LogConfig) -> None:
    """Validate public configuration before initialization."""
    if not config.name.strip():
        raise ValueError("LogConfig.name must not be empty")

    if config.max_bytes <= 0:
        raise ValueError("LogConfig.max_bytes must be greater than zero")

    if config.fallback_max_bytes <= 0:
        raise ValueError("LogConfig.fallback_max_bytes must be greater than zero")

    if config.backup_count < 0:
        raise ValueError("LogConfig.backup_count must not be negative")

    if config.fallback_backup_count < 0:
        raise ValueError("LogConfig.fallback_backup_count must not be negative")

    if config.max_log_files < 1:
        raise ValueError("LogConfig.max_log_files must be greater than zero")

    if config.log_age_days < 0:
        raise ValueError("LogConfig.log_age_days must not be negative")


# =============================================================================
# Name/path helpers
# =============================================================================


def _sanitize_app_name(name: str) -> str:
    """
    Convert an application/logger name into a safe filename component.

    Dots are preserved because logger names commonly use hierarchical names
    such as "aitype.runtime".
    """
    safe = name.replace("/", ".").replace("\\", ".").strip(".")

    if not safe:
        safe = "app"

    safe = "".join(char for char in safe if char.isalnum() or char in (".", "-", "_"))

    return safe or "app"


def _get_default_log_dir(app_name: str = "app") -> Path:
    """
    Return the platform-specific default application log directory.

    Linux:
        $XDG_STATE_HOME/<app>
        ~/.local/state/<app>

    macOS:
        ~/Library/Logs/<app>

    Windows:
        %LOCALAPPDATA%/<app>/Logs
    """
    safe_name = _sanitize_app_name(app_name)
    system = platform.system()

    if system == "Linux":
        base = os.environ.get("XDG_STATE_HOME")

        if base:
            return Path(base) / safe_name

        return Path.home() / ".local" / "state" / safe_name

    if system == "Darwin":
        return Path.home() / "Library" / "Logs" / safe_name

    if system == "Windows":
        base = os.environ.get("LOCALAPPDATA")

        if base:
            return Path(base) / safe_name / "Logs"

        return Path.home() / "AppData" / "Local" / safe_name / "Logs"

    return Path.home() / f".{safe_name}_logs"


def _get_fallback_log_file(
    safe_name: str,
    uid: int,
    pid: int,
) -> Path:
    """
    Return a per-process temporary fallback log path.

    A PID is included so different application processes do not accidentally
    share the same fallback file.
    """
    temp_dir = Path(tempfile.gettempdir())

    if platform.system() == "Windows":
        user = os.environ.get("USERNAME")

        if not user:
            try:
                user = getpass.getuser()
            except (OSError, KeyError):
                # Username discovery is best-effort only.
                user = str(uid)

        safe_user = "".join(
            char for char in user if char.isalnum() or char in ("-", "_")
        )

        if not safe_user:
            safe_user = str(uid)

        return temp_dir / f"{safe_name}-{safe_user}-{pid}.log"

    return temp_dir / f"{safe_name}-{uid}-{pid}.log"


# =============================================================================
# Secure filesystem helpers
# =============================================================================


def _ensure_directory(
    directory: Path,
    *,
    secure: bool,
) -> bool:
    """
    Create a directory if necessary.

    POSIX:
        - Newly created secure directories request mode 0700.
        - Existing secure directories are normalized to 0700.

    Windows:
        - Directory ACLs remain authoritative.
        - POSIX mode bits are not used as a security guarantee.
    """
    try:
        directory.mkdir(
            parents=True,
            exist_ok=True,
            mode=0o700 if secure else 0o755,
        )
    except OSError:
        return False

    if secure and os.name == "posix":
        with suppress(OSError):
            os.chmod(directory, 0o700)

    return True


def _secure_touch_file(
    filepath: Path,
    *,
    secure: bool,
) -> bool:
    """
    Create or touch a log file.

    POSIX:
        - secure=True: request 0600 and normalize existing file to 0600.
        - secure=False: create with default umask semantics, do not chmod
          existing files.

    Windows:
        - Windows ACLs remain authoritative.
        - No POSIX chmod-equivalent security claim is made.
    """
    if not _ensure_directory(filepath.parent, secure=secure):
        return False

    if os.name == "posix":
        flags = os.O_CREAT | os.O_WRONLY | os.O_APPEND
        mode = (stat.S_IRUSR | stat.S_IWUSR) if secure else 0o666

        try:
            fd = os.open(str(filepath), flags, mode)
        except OSError:
            return False

        try:
            if secure:
                with suppress(OSError):
                    os.fchmod(fd, stat.S_IRUSR | stat.S_IWUSR)
        finally:
            os.close(fd)

        if secure:
            with suppress(OSError):
                os.chmod(filepath, stat.S_IRUSR | stat.S_IWUSR)

        return True

    # Windows.
    try:
        filepath.touch(exist_ok=True)
        return True
    except OSError:
        return False


# =============================================================================
# Cleanup
# =============================================================================


def _clean_old_logs(
    log_pattern: str,
    *,
    max_files: int = 20,
    min_age_days: int = 30,
    exclude: Path | None = None,
) -> int:
    """
    Remove expired and excessive rotated logs.

    Policy:
        1. Remove files older than min_age_days.
        2. Keep at most max_files remaining files.
        3. Never remove `exclude`.

    Cleanup is strictly best-effort and never propagates filesystem failures
    to the host application.
    """
    removed = 0

    max_files = max(1, max_files)
    min_age_days = max(0, min_age_days)

    try:
        files = [Path(path) for path in glob.glob(log_pattern) if os.path.isfile(path)]
    except OSError:
        return 0

    if exclude is not None:
        try:
            excluded = exclude.resolve()
            files = [path for path in files if path.resolve() != excluded]
        except OSError:
            # If canonicalization fails, continue without exclusion filtering.
            pass

    if not files:
        return 0

    entries: list[tuple[Path, float]] = []

    for path in files:
        try:
            entries.append((path, path.stat().st_mtime))
        except OSError:
            continue

    entries.sort(
        key=lambda item: item[1],
        reverse=True,
    )

    cutoff = time.time() - (min_age_days * 86400)

    survivors: list[tuple[Path, float]] = []

    # -------------------------------------------------------------------------
    # 1. Remove expired logs.
    # -------------------------------------------------------------------------
    for path, mtime in entries:
        if mtime < cutoff:
            try:
                path.unlink()
                removed += 1
            except OSError:
                survivors.append((path, mtime))
        else:
            survivors.append((path, mtime))

    # -------------------------------------------------------------------------
    # 2. Enforce maximum file count.
    # -------------------------------------------------------------------------
    while len(survivors) > max_files:
        path, _ = survivors.pop()

        try:
            path.unlink()
            removed += 1
        except OSError:
            # Another process may have removed it, or the file may currently
            # be inaccessible. Either way, cleanup remains best-effort.
            pass

    return removed


# =============================================================================
# Handler creation
# =============================================================================


def _create_file_handler(
    filepath: Path,
    *,
    max_bytes: int,
    backup_count: int,
    level: int,
    secure: bool,
) -> logging.Handler | None:
    """Create a rotating file handler or return None on failure."""
    if not _secure_touch_file(
        filepath,
        secure=secure,
    ):
        return None

    try:
        handler = logging.handlers.RotatingFileHandler(
            filename=str(filepath),
            maxBytes=max_bytes,
            backupCount=backup_count,
            encoding="utf-8",
            delay=False,
        )
    except (OSError, ValueError):
        return None

    handler.setLevel(level)

    handler.setFormatter(
        logging.Formatter(
            "%(asctime)s [%(levelname)s] [pid:%(process)d] "
            "%(name)s (%(threadName)s): %(message)s"
        )
    )

    return handler


def _create_console_handler(
    level: int,
) -> logging.Handler | None:
    """
    Create a stderr console handler.

    This is infrastructure code, so a failure here must not propagate into
    application startup.
    """
    try:
        handler = logging.StreamHandler(sys.stderr)
        handler.setLevel(level)

        handler.setFormatter(logging.Formatter("[%(levelname)s] %(name)s: %(message)s"))

        return handler

    except Exception:  # noqa: BLE001
        # The logging infrastructure must not crash the host application.
        return None


# =============================================================================
# Queue infrastructure
# =============================================================================


def _stop_listener() -> None:
    global _QUEUE_LISTENER

    listener = _QUEUE_LISTENER
    if listener is None:
        return

    with suppress(Exception):
        listener.stop()

    _QUEUE_LISTENER = None


# =============================================================================
# Public API
# =============================================================================


def get_logger(name: str | None = None) -> logging.Logger:
    """
    Get an application logger instance.

    If name is None, the root logger is returned.
    """
    return logging.getLogger(name)


def setup_logger(
    config: LogConfig | None = None,
) -> logging.Logger:
    """
    Initialize the application-wide asynchronous logging system.

    Initialization is intentionally one-shot per process.

    If called again after initialization, the existing logging configuration
    is retained and the requested logger is returned.

    The function does not modify or remove handlers belonging to third-party
    loggers or previously configured host logging systems.
    """
    global _LOGGER_INITIALIZED
    global _QUEUE_LISTENER
    global _QUEUE_HANDLER
    global _LOG_QUEUE

    if config is None:
        config = LogConfig()

    _validate_config(config)

    with _INIT_LOCK:
        # ---------------------------------------------------------------------
        # Already initialized.
        # ---------------------------------------------------------------------
        if _LOGGER_INITIALIZED:
            return logging.getLogger(config.name)

        safe_name = _sanitize_app_name(config.name)
        level = _resolve_level(config.level)

        # ---------------------------------------------------------------------
        # Resolve paths.
        # ---------------------------------------------------------------------
        if config.log_dir is not None:
            target_dir = Path(config.log_dir).expanduser()
            secure_target_dir = False
        else:
            target_dir = _get_default_log_dir(safe_name)
            secure_target_dir = True

        log_file = target_dir / f"{safe_name}.log"

        fallback_file = _get_fallback_log_file(
            safe_name,
            _get_uid(),
            _get_pid(),
        )

        # ---------------------------------------------------------------------
        # Cleanup old logs.
        # ---------------------------------------------------------------------
        if config.clean_old_logs:
            _clean_old_logs(
                str(target_dir / f"{safe_name}.log*"),
                max_files=config.max_log_files,
                min_age_days=config.log_age_days,
                exclude=log_file,
            )

            _clean_old_logs(
                f"{fallback_file}*",
                max_files=5,
                min_age_days=7,
                exclude=fallback_file,
            )

        # ---------------------------------------------------------------------
        # Build output handlers.
        # ---------------------------------------------------------------------
        output_handlers: list[logging.Handler] = []

        if config.console:
            console_handler = _create_console_handler(level)

            if console_handler is not None:
                output_handlers.append(console_handler)

        # ---------------------------------------------------------------------
        # Main file.
        # ---------------------------------------------------------------------
        file_handler = _create_file_handler(
            log_file,
            max_bytes=config.max_bytes,
            backup_count=config.backup_count,
            level=level,
            secure=secure_target_dir,
        )

        if file_handler is not None:
            output_handlers.append(file_handler)

        # ---------------------------------------------------------------------
        # Fallback file.
        # ---------------------------------------------------------------------
        if file_handler is None:
            fallback_handler = _create_file_handler(
                fallback_file,
                max_bytes=config.fallback_max_bytes,
                backup_count=config.fallback_backup_count,
                level=level,
                secure=True,
            )

            if fallback_handler is not None:
                output_handlers.append(fallback_handler)

        # ---------------------------------------------------------------------
        # Absolute last resort.
        # ---------------------------------------------------------------------
        if not output_handlers:
            output_handlers.append(logging.NullHandler())

        # ---------------------------------------------------------------------
        # Create queue infrastructure.
        # ---------------------------------------------------------------------
        log_queue: queue.Queue[logging.LogRecord] = queue.Queue(-1)

        queue_handler = logging.handlers.QueueHandler(log_queue)
        queue_handler.setLevel(level)

        # Python 3.12+ supports respect_handler_level.
        # Python 3.11 (Debian 12) does not.
        listener_kwargs: dict[str, bool] = {}
        if sys.version_info >= (3, 12):
            listener_kwargs["respect_handler_level"] = True

        listener = logging.handlers.QueueListener(
            log_queue,
            *output_handlers,
            **listener_kwargs,
        )

        root = logging.getLogger()

        # ---------------------------------------------------------------------
        # IMPORTANT:
        #
        # We intentionally do NOT call:
        #
        #     root.handlers.clear()
        #
        # Doing so would destroy handlers installed by the host application
        # or other libraries.
        #
        # This module owns exactly one QueueHandler.
        # ---------------------------------------------------------------------
        root.addHandler(queue_handler)

        # Root-level filtering determines whether records reach our queue.
        root.setLevel(level)

        _LOG_QUEUE = log_queue
        _QUEUE_HANDLER = queue_handler
        _QUEUE_LISTENER = listener

        # Start the listener before marking initialization complete.
        listener.start()

        _LOGGER_INITIALIZED = True

        atexit.register(_stop_listener)

        return logging.getLogger(config.name)


# =============================================================================
# Explicit shutdown
# =============================================================================


def shutdown_logger() -> None:
    """
    Explicitly stop and detach this module's asynchronous logging system.

    Normally this is unnecessary because atexit handles interpreter shutdown.

    It is useful for tests, embedded applications, and controlled lifecycle
    management.
    """
    global _LOGGER_INITIALIZED
    global _QUEUE_HANDLER
    global _LOG_QUEUE

    with _INIT_LOCK:
        queue_handler = _QUEUE_HANDLER

        _stop_listener()

        if queue_handler is not None:
            root = logging.getLogger()

            with suppress(ValueError, RuntimeError):
                root.removeHandler(queue_handler)

        _QUEUE_HANDLER = None
        _LOG_QUEUE = None
        _LOGGER_INITIALIZED = False


# =============================================================================
# Test / demonstration
# =============================================================================


if __name__ == "__main__":
    config = LogConfig(
        name="desktop_app",
        console=True,
    )

    logger = setup_logger(config)

    logger.debug("debug message")
    logger.info("桌面日志初始化完毕，异步日志模式生效中")
    logger.warning("这是一条警告信息")

    default_dir = _get_default_log_dir("desktop_app")
    log_path = default_dir / "desktop_app.log"

    print(f"当前平台: {platform.system()}")
    print(f"主日志目录: {default_dir}")
    print(f"主日志文件: {log_path}")

    if log_path.exists():
        print(f"日志文件存在: {log_path.exists()}")

        if os.name == "posix":
            mode = stat.S_IMODE(log_path.stat().st_mode)
            print(f"日志文件权限: {oct(mode)}")

    # Allow the QueueListener to flush demonstration messages.
    time.sleep(0.1)

    shutdown_logger()
