"""
用法：
    python3 main.py          # 直接运行（调试）
    python3 main.py --ibus   # 由 IBus daemon 拉起
"""

# IBus engine process entry point.
import logging
import sys

from auri.infra.bootstrap import setup_process
from auri.infra.identity import TEXT_DOMAIN
from auri.adapters.service.ibus_service import IBusEngineService
from auri.infra.logger import LogConfig, setup_logger


def main() -> int:
    """Initialize the process and run the IBus service."""
    setup_process()

    is_ibus = "--ibus" in sys.argv

    logger = setup_logger(
        LogConfig(
            name=TEXT_DOMAIN,  #  ~/.local/state/{TEXT_DOMAIN}/{TEXT_DOMAIN}.log
            level=logging.INFO if is_ibus else logging.DEBUG,
            console=not is_ibus,  # 终端调试开启控制台，IBus 模式自动静默
        )
    )

    try:
        # 产物/env 快照：生产安静，异常才 WARN；完整 dump 走 doctor / AURI_DEBUG
        from auri.runtime_bootstrap import get_runtime, log_runtime_bootstrap

        log_runtime_bootstrap(get_runtime(), log=logger)
        IBusEngineService().run()
        return 0

    # Ctrl-C / SIGINT is a common way to terminate the IBus engine process.
    except KeyboardInterrupt:
        logger.info("Interrupted by user")
        return 0

    except Exception:
        logger.exception("Fatal error in IBus application")
        return 1


if __name__ == "__main__":
    sys.exit(main())
