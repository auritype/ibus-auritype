"""stash.py — ReentrancyGuard（重入隔离，Adapter-Stash，§9 Concurrency Model）。

优化改进说明：
------------
1. 修复状态穿透：drain 期间保持 processing 语义，确保补发期间激发的级联事件
   正确进入 FIFO 队列，由外层循环闭环消化。
2. 修复熔断击穿：overflowed 触发后严格 Fail-Closed，拒绝后续事件混入，防止
   清空队列后残留时序错乱事件。
3. 异常安全性增强：双层 finally 保证任何情况下 processing 状态一定复位；
   单个暂存事件执行异常不扩散，隔离故障并确保队列清空。
4. Typing 与性能微调：使用 collections.deque 显式类型，减少冗余开销。
"""

from __future__ import annotations

import logging
from collections import deque
from collections.abc import Callable
from contextlib import contextmanager
from typing import Any

log = logging.getLogger("auritype")

# 单次 unwind 的补发上限：防御宿主信号产生病理级联导致守护进程悬挂。
DEFAULT_MAX_DRAIN_PER_UNWIND = 1000
# platform-abi Focus Stash 默认容量；溢出 fail-closed，不得声称无损恢复。
DEFAULT_MAX_EVENTS = 32

EventItem = tuple[Callable[..., Any], tuple[Any, ...], dict[str, Any]]


class ReentrancyGuard:
    """单线程 GLib 主循环内的重入隔离器（Adapter-Stash）。

    只暂存观察类 E / 重入信号。按键输入不得入队、不得重放。
    """

    def __init__(
        self,
        max_drain_per_unwind: int = DEFAULT_MAX_DRAIN_PER_UNWIND,
        max_events: int = DEFAULT_MAX_EVENTS,
    ) -> None:
        self._is_processing = False
        self._draining = False
        self._stashed: deque[EventItem] = deque()
        self._max_drain = max(1, int(max_drain_per_unwind))
        self._max_events = max(1, int(max_events))
        self.overflowed = False

    # -- 查询 -----------------------------------------------------------------

    @property
    def is_processing(self) -> bool:
        """当前是否正处于一次 Runtime 派发（或补发 unwind）中。"""
        return self._is_processing

    @property
    def pending(self) -> int:
        """尚未补发的暂存事件数。"""
        return len(self._stashed)

    # -- 入口 -----------------------------------------------------------------

    @contextmanager
    def process_lock(self, what: str = "runtime-call"):
        """包围 S/I 入口点（process_key / reset / process_text）。

        在持有锁期间若发生重入（直接再次进入 process_lock 而未走
        queue_or_execute），视为编程错误并抛 RuntimeError。
        退出时在锁保护域内自动 `drain_stashed()`。

        例外：_draining 为 True 时允许重入——这是 drain_stashed 在合法补发
        暂存回调时持有的信号，确保 _send_focus / _send_content_type 等 E 事件
        能在 unwind 期间正常获取锁而不会触发误杀。
        """
        if self._is_processing and not self._draining:
            raise RuntimeError(
                f"ReentrancyGuard: runtime re-entered during '{what}'. "
                "Route E-events through queue_or_execute() instead."
            )
        self._is_processing = True
        try:
            yield
        finally:
            # 关键修复：drain 必须在 processing 解除前执行，确保补发产生的级联继续入队；
            # 嵌套 finally 确保即使 drain 抛出致命异常，processing 状态也一定复位。
            try:
                self.drain_stashed()
            finally:
                self._is_processing = False

    def queue_or_execute(
        self, fn: Callable[..., Any], *args: Any, **kwargs: Any
    ) -> bool:
        """E 事件统一入口。

        * 派发/补发中（is_processing）→ 入队，返回 False（延迟到 unwind 补发）。
        * 空闲 → 立即执行，返回 True。
        """
        if self._is_processing:
            # 熔断保持：一旦溢出，本周期彻底 fail-closed，拒绝后续事件混入破坏时序
            if self.overflowed:
                return False

            if len(self._stashed) >= self._max_events:
                self.overflowed = True
                log.error(
                    "ReentrancyGuard: stash overflow (cap=%d); fail-closed, "
                    "dropping observations until reset.",
                    self._max_events,
                )
                self._stashed.clear()
                return False

            self._stashed.append((fn, args, kwargs))
            return False

        fn(*args, **kwargs)
        return True

    def drain_stashed(self) -> int:
        """补发全部暂存事件（FIFO），返回补发数量。

        由外层循环消费，若回调触发新的 E 事件，会在 deque 尾部追加并被顺序消化。
        单个事件执行失败记录日志并不中断整个队列消化。

        _draining 标志确保补发的 E 事件回调可以合法进入 process_lock，
        避免因 _is_processing=True 导致的误杀 RuntimeError。
        """
        # 允许外部显式调用，保证独立调用时同样具备重入保护
        was_processing = self._is_processing
        was_draining = self._draining
        self._is_processing = True
        self._draining = True
        drained = 0

        try:
            while self._stashed:
                fn, args, kwargs = self._stashed.popleft()
                try:
                    fn(*args, **kwargs)
                except Exception:
                    log.exception(
                        "ReentrancyGuard: exception dispatched during stashed event '%r'",
                        fn,
                    )
                drained += 1

                if drained >= self._max_drain:
                    leftover = len(self._stashed)
                    log.error(
                        "ReentrancyGuard: drain limit %d reached, %d event(s) "
                        "dropped to prevent daemon hang (pathological cascading host signals).",
                        self._max_drain,
                        leftover,
                    )
                    self._stashed.clear()
                    self.overflowed = True
                    break
        finally:
            self._is_processing = was_processing
            self._draining = was_draining

        return drained

    # -- 清理 -----------------------------------------------------------------

    def reset(self) -> None:
        """清空暂存队列及溢出状态（会话重建 / 引擎销毁时调用）。"""
        self._stashed.clear()
        self.overflowed = False
