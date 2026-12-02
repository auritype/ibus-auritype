from __future__ import annotations

import logging
from typing import Sequence

from gi.repository import Gio, IBus  # type: ignore[attr-defined]

from auri.adapters.engine.base import AuriBaseEngine
from auri.adapters.relative_caret import get_relative_caret_monitor
from auri.adapters.service.engine_descs import EngineSpec
from auri.controller import EngineController

logger = logging.getLogger(__name__)


class AuriEngineFactory(IBus.Factory):
    """Auri 专属输入法引擎工厂。

    负责按需实例化引擎，分配 D-Bus Object Path，并维护存活实例生命周期。
    """

    def __init__(
        self,
        connection: Gio.DBusConnection,
        engines: Sequence[EngineSpec],
    ) -> None:
        super().__init__(connection=connection, object_path=IBus.PATH_FACTORY)
        self._connection = connection
        self._specs_by_name = {spec.name: spec for spec in engines}
        self._next_frontend_id = 0
        self._instances: dict[AuriBaseEngine, int] = {}
        # Engine 收不到相对光标；在 IBus 总线上窃听 InputContext 方法（ADR-0002 P1）。
        get_relative_caret_monitor().attach(connection)

    def do_create_engine(self, engine_name: str) -> IBus.Engine | None:
        """重写 IBus.Factory 虚方法：生产并装配 Engine。"""
        spec = self._specs_by_name.get(engine_name)
        if spec is None:
            logger.warning("Unknown engine requested: %s", engine_name)
            return None

        # 分配递增的唯一 D-Bus 路径和 ID
        path = self._allocate_engine_path()
        engine: AuriBaseEngine | None = None

        try:
            # 构造函数依赖注入：一步到位
            engine_cls = spec.engine_class
            engine = engine_cls(
                engine_name=spec.name,
                object_path=path,
                connection=self._connection,
            )
            if engine is None:
                logger.warning("Failed to factory engine '%s'", engine_name)
                return None

            #  监听销毁信号，在 IBus 销毁该 Engine 时解绑引用
            engine.connect("destroy", self._on_engine_destroy)

            # 存入实例池
            self._instances[engine] = self._next_frontend_id

            #  创建承载业务的大脑与双向通信桥
            bridge = EngineController(
                engine=engine,
                frontend_id=self._next_frontend_id,
            )

            # 将桥插到外壳上（连接完成）
            engine.connect_bridge(bridge)

            return engine

        except Exception:
            logger.exception("Failed to assemble engine '%s'", spec.name)
            # 异常回滚：如果引擎已部分构建，确保销毁 D-Bus 挂载
            if engine is not None:
                try:
                    engine.destroy()
                except Exception:
                    pass
            return None

    def _on_engine_destroy(self, engine: AuriBaseEngine) -> None:
        """当 Engine 被 IBus 销毁时，从实例池移除，让 GC 顺利回收。

        注意：绝对不要在此处调用 engine.destroy() 或 engine.do_destroy()，
        因为该方法正是处于 Engine 自身销毁的回调中。
        """
        self._instances.pop(engine, None)

    def instances(self) -> tuple[AuriBaseEngine, ...]:
        """返回当前所有存活的引擎实例快照。"""
        return tuple(self._instances)

    def flush_for_shutdown(self) -> None:
        """服务退出前：冲刷 deferred commit 并清空宿主 preedit。

        必须在 ``destroy()`` 之前、IBus 连接仍尽量可用时调用，避免
        pending_commit 丢字。总线已断时各实例自行吞异常。
        """
        for engine in list(self._instances):
            try:
                engine.emergency_flush()
            except Exception:
                logger.exception(
                    "emergency flush failed for engine instance %r", engine
                )

    def _allocate_engine_path(self) -> str:
        self._next_frontend_id += 1
        return f"/org/freedesktop/IBus/Engine/{self._next_frontend_id}"

    def destroy(self) -> None:
        """销毁工厂及旗下所有存活的引擎实例。"""
        # 先冲刷再销毁：destroy 路径历史上不 flush，会导致 idle 待提交丢字。
        self.flush_for_shutdown()

        # 1. 逐一销毁旗下所有存活的 Engine（使用公共 API .destroy()）
        for engine in list(self._instances):
            try:
                engine.destroy()
            except Exception:
                logger.exception("Error destroying engine instance %r", engine)

        self._instances.clear()
        get_relative_caret_monitor().detach()

        # 2. 关键：必须调用基类 destroy 注销 Factory 自身的 D-Bus 端点
        super().destroy()
