"""IBus engine service lifecycle."""

from __future__ import annotations

import logging
import signal
from typing import Final,Optional

from gi.repository import GLib, IBus  # type: ignore[attr-defined]

from auri.infra.identity import APP_NAME, SERVICE_NAME
from auri.adapters.config_monitor import panel_style_pref
from auri.adapters.service.engine_descs import list_engine_descs
from auri.adapters.service.factory import AuriEngineFactory
from auri.panel.client import get_client


logger: Final = logging.getLogger(__name__)




class IBusEngineService:
    """Own and run the lifecycle of the IBus engine service."""

    # 定义 D-Bus 申请服务名的回复描述映射，方便排查故障
    _REQUEST_NAME_REPLY_DESC = {
        IBus.BusRequestNameReply.PRIMARY_OWNER: "Primary owner (Success)",
        IBus.BusRequestNameReply.IN_QUEUE: (
            "In queue (Name is already owned by another running process "
            "which does not allow replacement)"
        ),
        IBus.BusRequestNameReply.EXISTS: (
            "Name already exists and cannot be replaced"
        ),
        IBus.BusRequestNameReply.ALREADY_OWNER: "Already owner (Success)",
    }

    def __init__(self) -> None:
        self._bus: IBus.Bus | None = None
        self._factory: AuriEngineFactory | None = None
        self._mainloop: GLib.MainLoop | None = None
        self._signal_source_ids: list[int] = []
        self._stopping: bool = False

    def run(self) -> None:
        """Run the IBus service until shutdown is requested."""

        try:
            self._initialize()
            self._register()
            self._serve()
        finally:
            self._shutdown()

    def quit(self) -> None:
        """Request graceful service shutdown (idempotent)."""
        if self._stopping:
            return
        self._stopping = True
        # 总线仍可能可用时先冲刷 deferred commit，避免退出丢字。
        self._flush_engines()
        if self._mainloop is None or not self._mainloop.is_running():
            return

        logger.info("Stopping %s IBus service...", APP_NAME)
        self._mainloop.quit()

    def _initialize(self) -> None:
        """Initialize the IBus connection and GLib main loop."""
        IBus.init()
        bus = IBus.Bus()
        if not bus.is_connected():
            raise RuntimeError("Cannot connect to ibus-daemon. Is IBus running?")

        self._bus = bus
        self._mainloop = GLib.MainLoop()
        self._connect_signals()

    def _register(self) -> None:
        """Public engines, factory, and the IBus service name."""

        bus = self._require_bus()
        connection = bus.get_connection()
        if connection is None:
            raise RuntimeError("Failed to get D-Bus connection from IBus.Bus")

        engines = list_engine_descs()

        self._factory = AuriEngineFactory(
            connection=connection,
            engines=engines,
        )

        self._claim_service_name(bus)

        # 预拉起候选面板：首个组合不承担面板冷启动。
        panel = get_client()
        panel.set_style(panel_style_pref())
        panel.start()

        # 尽早订阅 CaretRoot：GNOME 会话里若扩展已装好但尚未启用，顺手请 Shell 启用它。
        try:
            from auri.adapters.caret_root import ensure_watching

            ensure_watching()
        except Exception:
            logger.debug("CaretRoot watch setup failed", exc_info=True)

        # AT-SPI 冷 init 约数秒；放到 idle，避免首击组合卡死 IBus / 拖垮 shell。
        try:
            from auri.adapters.atspi_geometry import warmup_atspi

            GLib.idle_add(lambda: (warmup_atspi(), False)[1])
        except Exception:
            logger.debug("AT-SPI warmup schedule failed", exc_info=True)

        logger.info("%s IBus service running.", APP_NAME)

    def _serve(self) -> None:
        """Enter the service event loop."""

        mainloop = self._require_mainloop()
        mainloop.run()

    def _flush_engines(self) -> None:
        factory = self._factory
        if factory is None:
            return
        try:
            factory.flush_for_shutdown()
        except Exception:
            logger.exception("engine flush_for_shutdown failed")

    def _shutdown(self) -> None:
        """Release all resources owned by the service."""

        logger.info("Cleaning up %s IBus service...", APP_NAME)

        self._remove_signal_sources()
        # 再冲刷一次：SIGTERM 可能跳过 quit() 里的路径以外的竞态。
        self._flush_engines()
        get_client().shutdown()

        if self._factory is not None:
            self._factory.destroy()
            self._factory = None
        self._bus = None
        self._mainloop = None

        logger.info("%s IBus service stopped.", APP_NAME)

    def _connect_signals(self) -> None:
        """Connect IBus and POSIX lifecycle signals."""

        bus = self._require_bus()

        bus.connect("disconnected", self._on_bus_disconnected)

        for sig in (signal.SIGINT, signal.SIGTERM):
            source_id = GLib.unix_signal_add(
                GLib.PRIORITY_HIGH,
                sig,
                self._on_termination_signal,
            )
            self._signal_source_ids.append(source_id)

    def _remove_signal_sources(self) -> None:
        """Remove all GLib signal sources owned by this service."""

        for source_id in self._signal_source_ids:
            GLib.source_remove(source_id)

        self._signal_source_ids.clear()

    def _claim_service_name(
        self, bus: IBus.Bus, service_name: Optional[str] = None
    ) -> None:
        """Claim the D-Bus service name for this IBus engine service.

        Args:
            bus: Connected IBus.Bus instance.
            service_name: D-Bus service name to request. Defaults to self.SERVICE_NAME or SERVICE_NAME.

        Raises:
            RuntimeError: If the service name cannot be acquired.
        """
        target_name = service_name or getattr(self, "SERVICE_NAME", SERVICE_NAME)

        # 1. 标志位增加 DO_NOT_QUEUE：既然拿不到所有权就要抛出异常退出，就无需在总线中排队
        flags = (
            IBus.BusNameFlag.ALLOW_REPLACEMENT
            | IBus.BusNameFlag.REPLACE_EXISTING
            | IBus.BusNameFlag.DO_NOT_QUEUE
        )

        reply = bus.request_name(target_name, flags)

        # 2. 判定是否成功获取服务名
        success_replies = (
            IBus.BusRequestNameReply.PRIMARY_OWNER,
            IBus.BusRequestNameReply.ALREADY_OWNER,
        )

        if reply not in success_replies:
            detail = self._REQUEST_NAME_REPLY_DESC.get(reply, f"Unknown reply code: {reply}")
            error_msg = (
                f"Failed to acquire D-Bus service name '{target_name}' "
                f"(code={reply}: {detail}). "
                "Please check if an older instance is still running (try: `pkill -9 -f auritype`) "
                "and verify that this name matches the <component><name> in your IBus XML."
            )
            logger.error(error_msg)
            raise RuntimeError(error_msg)

        # 3. 修复日志中的变量引用
        logger.debug("Successfully claimed D-Bus service name: %s", target_name)
        
    def _on_bus_disconnected(self, _bus: IBus.Bus) -> None:
        """Stop the service when ibus-daemon disconnects."""

        logger.warning("IBus daemon disconnected unexpectedly.")
        # 总线多半已死，冲刷可能失败；仍 best-effort，随后退出不拖垮会话。
        self.quit()

    def _on_termination_signal(self) -> bool:
        """Handle SIGINT and SIGTERM through the GLib main loop."""

        logger.info("Received termination signal.")
        self.quit()
        return GLib.SOURCE_REMOVE

    def _require_bus(self) -> IBus.Bus:
        """Return the initialized IBus bus."""

        if self._bus is None:
            raise RuntimeError("IBus bus is not initialized")

        return self._bus

    def _require_mainloop(self) -> GLib.MainLoop:
        """Return the initialized GLib main loop."""

        if self._mainloop is None:
            raise RuntimeError("GLib main loop is not initialized")

        return self._mainloop
