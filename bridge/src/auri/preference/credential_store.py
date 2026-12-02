"""Binding for the optional ``auritype-cloud-helper`` credential subcommands (ADR-0019).

``libauri`` no longer touches Secret Service; API keys live behind the out-of-process
helper's ``credential store|delete|status|migrate-legacy`` CLI. This module only spawns
that binary — it never dlopens ``libauri`` and imports nothing heavy, so the preferences
window stays usable when the helper is not installed (涉密/端侧-only 交付)。

Helper contract (exit code = ``abs(auri_status_t)``, 与 auri.h 对齐)::

    credential store <provider>           secret on stdin (never argv/env)
    credential delete <provider>
    credential status <provider>          stdout: configured | not_configured | locked
    credential migrate-legacy <config>    legacy plaintext key → keyring, scrub file

    exit 0 ok · 2 invalid arg · 6 unavailable (keyring/Secret Service down/locked) · 8 internal
"""

from __future__ import annotations

from enum import IntEnum
import os
from pathlib import Path
import shutil
import subprocess
from typing import Any, Sequence, cast

# 与 runtime/c-abi/include/auri.h 对齐的状态码（helper 退出码 = abs(status)）
AURI_SUCCESS = 0
AURI_ERR_INVALID_ARG = -2
AURI_ERR_TIMEOUT = -5
AURI_ERR_UNAVAILABLE = -6
AURI_ERR_INTERNAL = -8

AURI_CREDENTIAL_NOT_CONFIGURED = 0
AURI_CREDENTIAL_CONFIGURED = 1
AURI_CREDENTIAL_LOCKED = 2

HELPER_NAME = "auritype-cloud-helper"
HELPER_ENV = "AURITYPE_CLOUD_HELPER"  # 仅当次进程显式覆盖；勿写入长期会话配置
_SYSTEM_HELPER_DIRS = ("/usr/libexec", "/usr/local/libexec", "/usr/lib/auritype")

# 交互式解锁钱包可能很慢；status 必须快。
_TIMEOUT_WRITE_S = 120.0
_TIMEOUT_STATUS_S = 15.0
_TIMEOUT_MIGRATE_S = 60.0

HELPER_MISSING_MESSAGE = (
    "未安装可选组件 auritype-cloud-helper：云端助手与 API 密钥管理不可用"
    "（端侧输入与精排不受影响）。安装：sudo apt install auritype-cloud-helper"
)
# 兼容旧私有名
_HELPER_MISSING_MESSAGE = HELPER_MISSING_MESSAGE


class CredentialState(IntEnum):
    NOT_CONFIGURED = AURI_CREDENTIAL_NOT_CONFIGURED
    CONFIGURED = AURI_CREDENTIAL_CONFIGURED
    LOCKED = AURI_CREDENTIAL_LOCKED


class CredentialStoreError(RuntimeError):
    #: True 仅当 helper 二进制缺席（UI 据此显示「未安装」而非「密钥环锁定」）。
    helper_missing = False

    def __init__(self, status: int, message: str | None = None):
        self.status = status
        if message is None:
            if status == AURI_ERR_UNAVAILABLE:
                message = "Secret Service is unavailable or the keyring is locked."
            elif status == AURI_ERR_INVALID_ARG:
                message = "The provider or API key is invalid."
            elif status == AURI_ERR_TIMEOUT:
                message = "The credential helper timed out."
            elif status == AURI_ERR_INTERNAL:
                message = "Secret Service could not complete the operation."
            else:
                message = "Credential operation failed; update auritype-cloud-helper and retry."
        super().__init__(message)


class HelperMissingError(CredentialStoreError):
    """``auritype-cloud-helper`` 未安装 / 不可执行（可选包，缺席合法）。"""

    helper_missing = True

    def __init__(self) -> None:
        super().__init__(AURI_ERR_UNAVAILABLE, _HELPER_MISSING_MESSAGE)


def _candidate_paths() -> Sequence[str]:
    out: list[str] = []
    override = os.environ.get(HELPER_ENV)
    if override:
        out.append(override)
    found = shutil.which(HELPER_NAME)
    if found:
        out.append(found)
    out.extend(os.path.join(d, HELPER_NAME) for d in _SYSTEM_HELPER_DIRS)
    # 已知安装布局：<prefix>/share/auritype/python/auri/preference/ → <prefix>/libexec/
    here = Path(__file__).resolve()
    for parent in here.parents:
        if parent.name == "python" and parent.parent.name == "auritype":
            out.append(str(parent.parent.parent.parent / "libexec" / HELPER_NAME))
            break
    return out


def find_helper() -> str | None:
    """返回可执行 helper 路径；缺席返回 ``None``（不抛错）。"""
    for cand in _candidate_paths():
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


def helper_available() -> bool:
    return find_helper() is not None


def _map_exit_code(code: int) -> int:
    if code == 0:
        return AURI_SUCCESS
    if code in (126, 127):
        raise HelperMissingError()
    if code in (2, 5, 6, 8):
        return -code
    return AURI_ERR_INTERNAL


def _run(
    args: Sequence[str],
    *,
    stdin: bytes | bytearray | None = None,
    timeout: float,
) -> str:
    helper = find_helper()
    if helper is None:
        raise HelperMissingError()
    try:
        proc = subprocess.Popen(
            [helper, "credential", *args],
            stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,  # 子进程诊断不得回显到偏好页 / 日志
            close_fds=True,
        )
    except FileNotFoundError as error:
        raise HelperMissingError() from error
    except PermissionError as error:
        raise HelperMissingError() from error
    except OSError as error:
        raise CredentialStoreError(AURI_ERR_INTERNAL) from error
    try:
        out, _ = proc.communicate(
            input=cast(Any, stdin),  # bytearray 免拷贝；communicate 内部走 memoryview
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as error:
        proc.kill()
        proc.communicate()
        raise CredentialStoreError(AURI_ERR_TIMEOUT) from error
    except BrokenPipeError as error:
        proc.kill()
        proc.wait()
        raise CredentialStoreError(AURI_ERR_UNAVAILABLE) from error
    status_code = _map_exit_code(proc.returncode)
    if status_code != AURI_SUCCESS:
        raise CredentialStoreError(status_code)
    return out.decode("utf-8", "replace") if out else ""


def _validate_provider(provider: str) -> str:
    encoded = provider.encode("utf-8")
    if (
        not encoded
        or len(encoded) > 64
        or provider.startswith("-")
        or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in provider)
    ):
        raise CredentialStoreError(AURI_ERR_INVALID_ARG)
    return provider


def _zero(buf: bytearray) -> None:
    buf[:] = b"\0" * len(buf)


def store(provider: str, secret: bytearray) -> None:
    try:
        provider = _validate_provider(provider)
        if not secret or len(secret) > 4096 or 0 in secret:
            raise CredentialStoreError(AURI_ERR_INVALID_ARG)
        _run(["store", provider], stdin=secret, timeout=_TIMEOUT_WRITE_S)
    finally:
        _zero(secret)


def delete(provider: str) -> None:
    _run(
        ["delete", _validate_provider(provider)],
        timeout=_TIMEOUT_WRITE_S,
    )


_STATE_TOKENS = {
    "configured": CredentialState.CONFIGURED,
    "1": CredentialState.CONFIGURED,
    "not_configured": CredentialState.NOT_CONFIGURED,
    "not-configured": CredentialState.NOT_CONFIGURED,
    "0": CredentialState.NOT_CONFIGURED,
    "locked": CredentialState.LOCKED,
    "2": CredentialState.LOCKED,
}


def status(provider: str) -> CredentialState:
    out = _run(
        ["status", _validate_provider(provider)],
        timeout=_TIMEOUT_STATUS_S,
    )
    token = out.strip().lower()
    try:
        return _STATE_TOKENS[token]
    except KeyError as error:
        raise CredentialStoreError(AURI_ERR_INTERNAL) from error


def migrate_legacy_config(path: str | os.PathLike[str]) -> None:
    """旧明文密钥迁入密钥环。helper 缺席时静默跳过（无处可迁，且不应报错打扰）。"""
    encoded = os.fsencode(Path(path))
    if not encoded or len(encoded) > 4096 or b"\0" in encoded:
        raise CredentialStoreError(AURI_ERR_INVALID_ARG)
    try:
        _run(
            ["migrate-legacy", os.fsdecode(encoded)],
            timeout=_TIMEOUT_MIGRATE_S,
        )
    except HelperMissingError:
        return
