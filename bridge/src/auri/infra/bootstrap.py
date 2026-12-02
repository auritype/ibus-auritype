"""IBus component process bootstrap and runtime environment initialization."""

import os
from pathlib import Path
import gettext
import locale
import sys
from auri.infra.identity import TEXT_DOMAIN  # noqa: F401
import gi  # type: ignore

# 1. 动态库版本锁定：必须在模块最顶层执行，保证任何后续导入前生效
gi.require_version("IBus", "1.0")
gi.require_version("GObject", "2.0")


def resolve_localedir() -> str:
    """动态解析 gettext 语言包目录"""
    # 1. 优先读取环境变量（本地测试、CI 或包装器脚本覆盖极度方便）
    if env_dir := os.environ.get("AURITYPE_LOCALEDIR"):
        return env_dir

    # 2. 本地开发环境探测：如果在源码树内（例如项目根目录下的 locale/）
    repo_locale = Path(__file__).resolve().parents[2] / "locale"
    if repo_locale.is_dir():
        return str(repo_locale)

    # 3. 生产环境系统级探测（兼容 /usr 和 /usr/local）
    for sys_dir in ("/usr/share/locale", "/usr/local/share/locale"):
        if Path(sys_dir).is_dir():
            return sys_dir

    return "/usr/share/locale"


def setup_process() -> None:
    """初始化进程级属性（异常拦截、本地化与多语言）"""
    # 避免 Ubuntu Apport 替换默认 excepthook，减少输入法延迟
    if sys.excepthook is not sys.__excepthook__:
        sys.excepthook = sys.__excepthook__

    # 1. 感知系统 Locale
    locale.setlocale(locale.LC_ALL, "")

    # 2. 动态绑定 gettext
    localedir = resolve_localedir()
    gettext.bindtextdomain(TEXT_DOMAIN, localedir)
    gettext.textdomain(TEXT_DOMAIN)
