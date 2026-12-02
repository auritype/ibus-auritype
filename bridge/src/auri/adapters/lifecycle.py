# auri/lifecycle.py
"""lifecycle.py — enable / disable / destroy 编排（composition）。"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Optional

from auri.abi.types import safe_auri_output

if TYPE_CHECKING:
    from auri.adapters.config_monitor import IBusConfigMonitor
    from auri.adapters.frame_renderer import IBusFrameRenderer
    from auri.domain.session import Session

logger = logging.getLogger(__name__)


class IBusLifecycle:
    """IBus 引擎启用 / 停用 / 销毁编排。

    不负责 engine_instances 登记；unregister 由 AuriBaseEngine.do_destroy 完成。
    """

    def __init__(
        self,
        engine: Any,
        session: Session,
        renderer: IBusFrameRenderer,
        config: Optional[IBusConfigMonitor] = None,
    ) -> None:
        self._engine = engine
        self._session = session
        self._renderer = renderer
        self._config = config

    def set_config(self, config: IBusConfigMonitor) -> None:
        """若构造时 config 尚未就绪，可在装配末尾补绑。"""
        self._config = config

    def enable(self) -> None:
        logger.info("engine enabled sid=%d", self._session.sid)
        self._session.queue_or_execute(self._send_enable)

    def _send_enable(self) -> None:
        """Re-publish caps and reload overlay. Session-local 中/英 is kept."""
        with self._session.process_lock("enable"):
            self._session.clear_callback_refs()
            self._session.activate_raw()
            out = self._session.reload_config_raw()
            with safe_auri_output(out) as frame:
                self._renderer.apply_input_frame(frame.contents)

    def disable(self) -> None:
        # 分步 best-effort：总线半死时仍尽量上屏 pending、清 preedit。
        try:
            self._renderer.flush_pending_commit()
        except Exception:
            logger.exception("flush_pending_commit during disable failed")
        try:
            self._renderer.hide_panel()
        except Exception:
            logger.exception("hide_panel during disable failed")
        try:
            self._renderer.clear_preedit_on_ibus()
        except Exception:
            logger.exception("clear_preedit during disable failed")
        logger.info("engine disabled sid=%d", self._session.sid)

    def destroy(self) -> None:
        """取消配置监视并销毁 session。

        退出路径必须先 flush：SIGTERM / factory.destroy 常跳过 ``do_disable``，
        否则 idle 待提交会丢字。flush 幂等。不负责 unregister（由 Engine 负责）。
        """
        try:
            self.disable()
        except Exception:
            logger.exception("emergency disable during destroy failed")

        if self._config is not None:
            try:
                self._config.cancel()
            except Exception:
                logger.exception("config monitor cancel failed")
            self._config = None

        try:
            self._session.destroy()
        except Exception:
            logger.exception("session.destroy failed")

        logger.info(
            "engine lifecycle destroyed sid=%s", getattr(self._session, "sid", "?")
        )
