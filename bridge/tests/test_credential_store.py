"""credential_store → ``auritype-cloud-helper credential …`` CLI（ADR-0019）。

用可执行的假 helper 脚本替代真二进制：校验 argv / stdin / 退出码映射 / 缺席降级。
"""

import stat
import sys
import threading
import time

import pytest

from auri.preference import credential_store
from auri.preference.credential_store import (
    AURI_ERR_INTERNAL,
    AURI_ERR_INVALID_ARG,
    AURI_ERR_UNAVAILABLE,
    CredentialState,
    CredentialStoreError,
    HelperMissingError,
)
from auri.preference.user_config import config_file_lock


def _fake_helper(tmp_path, body: str, name: str = "auritype-cloud-helper") -> str:
    path = tmp_path / name
    path.write_text(f"#!{sys.executable}\n{body}\n")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return str(path)


@pytest.fixture
def use_helper(monkeypatch):
    def _use(path):
        monkeypatch.setattr(credential_store, "find_helper", lambda: path)

    return _use


def test_store_passes_secret_on_stdin_only_and_zeroizes(tmp_path, use_helper):
    log = tmp_path / "log"
    use_helper(
        _fake_helper(
            tmp_path,
            "import sys\n"
            f"open({str(log)!r}, 'w').write(repr(sys.argv[1:]) + '|' + sys.stdin.read())",
        )
    )
    secret = bytearray(b"synthetic-key")
    credential_store.store("deepseek", secret)

    argv, stdin = log.read_text().split("|", 1)
    assert argv == repr(["credential", "store", "deepseek"])
    assert stdin == "synthetic-key"
    assert "synthetic-key" not in argv
    assert secret == b"\0" * len(secret)


@pytest.mark.parametrize(
    "exit_code,expected",
    [
        (2, AURI_ERR_INVALID_ARG),
        (6, AURI_ERR_UNAVAILABLE),
        (8, AURI_ERR_INTERNAL),
        (42, AURI_ERR_INTERNAL),
    ],
)
def test_store_zeroizes_and_maps_exit_codes(tmp_path, use_helper, exit_code, expected):
    use_helper(
        _fake_helper(tmp_path, f"import sys\nsys.stdin.read()\nsys.exit({exit_code})")
    )
    secret = bytearray(b"synthetic-key")

    with pytest.raises(CredentialStoreError) as info:
        credential_store.store("deepseek", secret)

    assert info.value.status == expected
    assert not info.value.helper_missing
    assert secret == b"\0" * len(secret)


def test_store_rejects_invalid_input_without_spawning(use_helper):
    use_helper("/nonexistent/should-not-run")
    for provider, secret in (
        ("", b"k"),
        ("-x", b"k"),
        ("deepseek", b""),
        ("deepseek", b"a\0b"),
    ):
        buf = bytearray(secret)
        with pytest.raises(CredentialStoreError) as info:
            credential_store.store(provider, buf)
        assert info.value.status == AURI_ERR_INVALID_ARG
        assert buf == b"\0" * len(buf)


@pytest.mark.parametrize(
    "stdout,state",
    [
        ("configured\n", CredentialState.CONFIGURED),
        ("not_configured\n", CredentialState.NOT_CONFIGURED),
        ("locked\n", CredentialState.LOCKED),
    ],
)
def test_status_parses_helper_stdout(tmp_path, use_helper, stdout, state):
    use_helper(_fake_helper(tmp_path, f"print({stdout.strip()!r})"))
    assert credential_store.status("deepseek") is state


def test_status_garbage_is_internal_error(tmp_path, use_helper):
    use_helper(_fake_helper(tmp_path, "print('???')"))
    with pytest.raises(CredentialStoreError) as info:
        credential_store.status("deepseek")
    assert info.value.status == AURI_ERR_INTERNAL


def test_delete_invokes_helper(tmp_path, use_helper):
    log = tmp_path / "log"
    use_helper(
        _fake_helper(
            tmp_path,
            f"import sys\nopen({str(log)!r}, 'w').write(' '.join(sys.argv[1:]))",
        )
    )
    credential_store.delete("deepseek")
    assert log.read_text() == "credential delete deepseek"


def test_helper_missing_raises_clear_error(monkeypatch):
    monkeypatch.setattr(credential_store, "find_helper", lambda: None)

    for call in (
        lambda: credential_store.status("deepseek"),
        lambda: credential_store.delete("deepseek"),
        lambda: credential_store.store("deepseek", bytearray(b"k")),
    ):
        with pytest.raises(HelperMissingError) as info:
            call()
        assert info.value.helper_missing
        assert info.value.status == AURI_ERR_UNAVAILABLE
        assert "auritype-cloud-helper" in str(info.value)


def test_find_helper_uses_path_and_override(tmp_path, monkeypatch):
    helper = _fake_helper(tmp_path, "pass")
    monkeypatch.delenv(credential_store.HELPER_ENV, raising=False)
    monkeypatch.setattr(credential_store, "_SYSTEM_HELPER_DIRS", ())
    monkeypatch.setenv("PATH", str(tmp_path))
    assert credential_store.find_helper() == helper
    assert credential_store.helper_available()

    monkeypatch.setenv("PATH", "/nonexistent")
    assert credential_store.find_helper() is None
    monkeypatch.setenv(credential_store.HELPER_ENV, helper)
    assert credential_store.find_helper() == helper


def test_migrate_legacy_is_silent_noop_without_helper(monkeypatch, tmp_path):
    monkeypatch.setattr(credential_store, "find_helper", lambda: None)
    credential_store.migrate_legacy_config(tmp_path / "config.toml")


def test_migration_waits_for_python_config_lock(tmp_path, use_helper):
    """helper 的 migrate-legacy 与偏好页共用 config.toml.lock flock。"""
    config_path = tmp_path / "config.toml"
    lock_path = f"{config_path}.lock"
    use_helper(
        _fake_helper(
            tmp_path,
            "import fcntl, os\n"
            f"fd = os.open({lock_path!r}, os.O_CREAT | os.O_RDWR, 0o600)\n"
            "fcntl.flock(fd, fcntl.LOCK_EX)",
        )
    )
    started = threading.Event()
    completed = threading.Event()
    errors = []

    def migrate():
        started.set()
        try:
            credential_store.migrate_legacy_config(config_path)
        except Exception as error:
            errors.append(error)
        finally:
            completed.set()

    with config_file_lock(config_path):
        worker = threading.Thread(target=migrate)
        worker.start()
        assert started.wait(timeout=1)
        time.sleep(0.3)
        assert not completed.is_set(), "helper migration must wait on the shared flock"

    worker.join(timeout=5)
    assert not worker.is_alive()
    assert not errors
    assert completed.is_set()
