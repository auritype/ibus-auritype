#!/usr/bin/env python3
"""§31A Host Output Ordering（I22）平台侧回归。

组合中按标点，Runtime 会把同一按键产生的多条 Commit 按文档序合并进帧的
单 commit 通道（词条 then 标点）。平台适配层必须保证这份文本：

* 恰好上屏一次（不重复 → 「我们，我们，」）；
* 延迟中的旧 Commit 不得被新 Commit 抢序或覆盖（不丢字 / 不乱序）。

本测试用假的 IBus engine / Session 直接驱动 `IBusFrameRenderer` 的 commit
路径；不依赖真实 IBus 会话。
"""

from __future__ import annotations

import ctypes
import types
import unittest

from auri.abi.types import (
    AURI_DISPO_CONSUMED,
    AURI_SUCCESS,
    auri_candidate_t,
    auri_string_t,
)
from auri.adapters.frame_renderer import IBusFrameRenderer
from auri.panel import protocol as panel_proto
from auri.preference.user_config import DEFAULT_PAGE_SIZE
from panel_fakes import FakePanelClient, fake_presenter


def _abi_string_t(text: str, keep: list | None = None) -> auri_string_t:
    """构造 string_to_py 可解码的借用 auri_string_t（真实结构体）。"""
    raw = text.encode("utf-8")
    buf = ctypes.create_string_buffer(raw, len(raw))
    if keep is not None:
        keep.append(buf)
    out = auri_string_t()
    out.size = ctypes.sizeof(auri_string_t)
    out.data = ctypes.cast(buf, ctypes.POINTER(ctypes.c_uint8))
    out.len = len(raw)
    return out


def _abi_string(text: str):
    """``string_to_py`` 可消费的借用字符串视图（data + len）。"""
    raw = text.encode("utf-8")
    buf = ctypes.create_string_buffer(raw, len(raw))
    return types.SimpleNamespace(
        data=ctypes.cast(buf, ctypes.c_void_p),
        len=len(raw),
        _keepalive=buf,
    )


class _Text:
    def __init__(self, value: str) -> None:
        self._value = value

    @staticmethod
    def new_from_string(value: str) -> "_Text":
        return _Text(value)

    def get_text(self) -> str:
        return self._value


class _Commit:
    def __init__(self, text: str) -> None:
        self.contents = types.SimpleNamespace(text=_abi_string(text))


class _Preedit:
    def __init__(self, text: str, cursor: int | None = None) -> None:
        # ABI cursor 为 UTF-8 字节偏移；缺省落在串尾（敲字过程的常态）。
        raw = text.encode("utf-8")
        self.contents = types.SimpleNamespace(
            size=0,
            text=_abi_string(text),
            cursor=len(raw) if cursor is None else int(cursor),
            spans=None,
            num_spans=0,
            span_stride=0,
        )


class _Frame:
    """仅暴露 frame_renderer 读取的 auri_output_t 字段。"""

    def __init__(self, commit: str | None = None, preedit: str | None = None):
        self.commit = _Commit(commit) if commit else None
        self.preedit = _Preedit(preedit) if preedit is not None else None
        self.candidates = None
        self.prediction = None
        self.error = AURI_SUCCESS
        self.disposition = AURI_DISPO_CONSUMED
        self.epoch = None
        self.frame_id = 0
        self.mode = 0
        self.execution_state = 0
        self.lock_obs = 0


class _FakeEngine:
    def __init__(self) -> None:
        self.commits: list[str] = []
        self.preedits: list[str] = []
        # (text, cursor, visible) —— 记录写给宿主的真实 preedit 光标。
        self.preedit_updates: list[tuple[str, int, bool]] = []

    def commit_text(self, text) -> None:
        self.commits.append(text.get_text())

    def update_preedit_text(self, text, cursor, visible) -> None:
        self.preedits.append(text.get_text())
        self.preedit_updates.append((text.get_text(), int(cursor), bool(visible)))

    def hide_preedit_text(self) -> None:
        pass


class _FakeSession:
    sid = 1

    def accept_sync_frame(self, _o) -> bool:
        return True

    def queue_or_execute(self, *_args, **_kwargs) -> bool:
        return True

    def continuation_diag_raw(self) -> int:
        return 0


def _renderer() -> tuple[IBusFrameRenderer, _FakeEngine]:
    renderer, engine, _client = _renderer_with_panel()
    return renderer, engine


def _renderer_with_panel() -> tuple[IBusFrameRenderer, _FakeEngine, FakePanelClient]:
    engine = _FakeEngine()
    presenter, client = fake_presenter()
    renderer = IBusFrameRenderer(engine, session=_FakeSession(), presenter=presenter)
    return renderer, engine, client


class CommitOrderingTests(unittest.TestCase):
    def test_merged_commit_lands_exactly_once(self) -> None:
        renderer, engine = _renderer()

        renderer.apply_input_frame(_Frame(preedit="wm"))
        self.assertEqual(engine.commits, [])

        # 同一按键的两条 Commit 已由 Runtime 按文档序合并为「我们，」。
        renderer.apply_input_frame(_Frame(commit="我们，"))
        self.assertFalse(renderer.clause_residual_armed())
        self.assertEqual(
            engine.commits,
            ["我们，"],
            "一条完整 commit 立即上屏（拆条会让终端丢掉前一条）",
        )
        self.assertIsNone(renderer._pending_commit)

        # 重复 flush（idle + 下一键前置 flush）不得二次上屏。
        renderer.flush_pending_commit()
        self.assertEqual(engine.commits, ["我们，"])

        # KeyRelease 空帧不得再次提交。
        renderer.apply_input_frame(_Frame(), replace_projection=False)
        renderer.flush_pending_commit()
        self.assertEqual(
            engine.commits, ["我们，"], "同一按键不得两次上屏同样内容"
        )

    def test_clause_commit_with_residual_lands_once(self) -> None:
        renderer, engine = _renderer()

        renderer.apply_input_frame(_Frame(preedit="ceshiy"))
        renderer.apply_input_frame(_Frame(commit="测试，", preedit="y"))

        self.assertEqual(
            engine.commits, ["测试，"], "残部继续组合 → 一次性提交（词条 + 标点）"
        )
        self.assertTrue(renderer.clause_residual_armed(), "残部还在时要挡住上屏回声 Reset")
        self.assertIsNone(renderer._pending_commit)
        renderer.flush_pending_commit()
        self.assertEqual(engine.commits, ["测试，"])

    def test_deferred_commit_is_not_overtaken_by_newer_commit(self) -> None:
        renderer, engine = _renderer()

        renderer.apply_input_frame(_Frame(commit="你好"))
        self.assertEqual(engine.commits, ["你好"], "按文档序立即上屏")

        # 新帧带残部 preedit：旧 Commit 已落地，新 Commit 紧随其后。
        renderer.apply_input_frame(_Frame(commit="，", preedit="y"))
        renderer.flush_pending_commit()

        self.assertEqual(
            engine.commits,
            ["你好", "，"],
            "Host 必须按文档序收到旧 Commit 再收到新 Commit",
        )

    def test_deferred_commit_is_not_dropped(self) -> None:
        renderer, engine = _renderer()

        renderer.apply_input_frame(_Frame(commit="你好"))
        renderer.apply_input_frame(_Frame(commit="世界"))
        renderer.flush_pending_commit()

        self.assertEqual(engine.commits, ["你好", "世界"], "旧 Commit 不得被覆盖丢失")


class HeaderPreeditTests(unittest.TestCase):
    """拼音在面板 header。宿主 preedit 保持空白。"""

    def test_host_stays_empty_while_panel_shows_preedit(self) -> None:
        renderer, engine, client = _renderer_with_panel()

        for text in ("n", "ni", "niha", "nihao"):
            renderer.apply_input_frame(_Frame(preedit=text))

        self.assertEqual(engine.preedit_updates, [("", 0, False)])
        shows = client.of(panel_proto.Show)
        self.assertTrue(shows)
        self.assertEqual(shows[-1].preedit, panel_proto.Preedit("nihao", 5))

    def test_host_without_preedit_capability_skips_ibus(self) -> None:
        """宿主无 PREEDIT_TEXT：不调用 IBus，拼音仍进面板 header。"""
        renderer, engine, client = _renderer_with_panel()
        renderer.set_host_preedit_capable(False)

        renderer.apply_input_frame(_Frame(preedit="nihao"))

        self.assertEqual(engine.preedit_updates, [])
        shows = client.of(panel_proto.Show)
        self.assertEqual(shows[-1].preedit, panel_proto.Preedit("nihao", 5))


class PanelPagingTests(unittest.TestCase):
    """Runtime 发全部候选；面板按 page_size 切页并显示页数，序号按页内位置。"""

    @staticmethod
    def _candidates(num: int = 5, page: int = 0, highlighted: int = 0):
        """构造 auri_candidates_t 的 stride 数组（真实 ctypes 结构体）。"""
        item_size = ctypes.sizeof(auri_candidate_t)
        buf = ctypes.create_string_buffer(item_size * max(int(num), 1))
        keep: list = [buf]
        for i in range(int(num)):
            cand = auri_candidate_t.from_buffer(buf, i * item_size)
            cand.size = item_size
            cand.text = _abi_string_t(f"c{i}", keep)
            # Runtime 的全局 1–9/0 循环标签。
            cand.label = _abi_string_t(str((i + 1) % 10), keep)
        return types.SimpleNamespace(
            num=int(num),
            page=int(page),
            highlighted=int(highlighted),
            items=ctypes.addressof(buf),
            item_stride=item_size,
            _keepalive=keep,
        )

    def test_page_size_reported_so_panel_shows_paging(self) -> None:
        renderer, _engine, client = _renderer_with_panel()
        # 12 条候选、每页 DEFAULT_PAGE_SIZE → ceil(12 / size) 页 ⇒ 面板画出 ‹ ›。
        pages = (12 + DEFAULT_PAGE_SIZE - 1) // DEFAULT_PAGE_SIZE
        renderer._render_candidates(
            self._candidates(num=12), page_size=DEFAULT_PAGE_SIZE, page=0
        )
        show = client.last_show
        self.assertEqual(len(show.candidates), DEFAULT_PAGE_SIZE, "只发当前页")
        self.assertEqual((show.page, show.page_count), (0, pages))

    def test_single_page_has_no_paging(self) -> None:
        renderer, _engine, client = _renderer_with_panel()
        renderer._render_candidates(
            self._candidates(num=DEFAULT_PAGE_SIZE),
            page_size=DEFAULT_PAGE_SIZE,
            page=0,
        )
        self.assertEqual(client.last_show.page_count, 1)

    def test_unknown_page_size_is_one_bounded_page(self) -> None:
        renderer, _engine, client = _renderer_with_panel()
        renderer._render_candidates(self._candidates(num=200), page_size=0, page=0)
        show = client.last_show
        self.assertEqual(len(show.candidates), 10, "未知每页条数 → 单页 10 条")

    def test_later_page_slices_and_relabels_by_slot(self) -> None:
        """page=2、页内高亮 1：发第 3 页切片；序号按页内位置（数字键选页内第 n 个）。"""
        renderer, _engine, client = _renderer_with_panel()
        renderer._render_candidates(
            self._candidates(num=12, page=2, highlighted=1), page_size=5, page=2
        )
        show = client.last_show
        self.assertEqual([c.text for c in show.candidates], ["c10", "c11"])
        self.assertEqual([c.label for c in show.candidates], ["1", "2"])
        self.assertEqual((show.page, show.page_count, show.highlight), (2, 3, 1))

    def test_page_index_out_of_range_is_clamped(self) -> None:
        renderer, _engine, client = _renderer_with_panel()
        renderer._render_candidates(self._candidates(num=6), page_size=5, page=9)
        show = client.last_show
        self.assertEqual((show.page, [c.text for c in show.candidates]), (1, ["c5"]))


if __name__ == "__main__":
    unittest.main()
