#!/usr/bin/env python3
"""全量 Commit 的送达契约：**一条完整 commit，之后不再碰宿主 preedit**。

现场：VS Code integrated terminal（xterm.js）里 `nihao：`/`nihao！`/`nihao，` 只上屏标点，
gedit 全对。逐键日志证明引擎帧完全正确（「你好：」9 字节），差别在送达之后：
xterm.js 在 `compositionend` 里用 `setTimeout(0)` 才去读隐藏 textarea 的值，
我们在同一回合紧接着发 `update_preedit_text("")` + `hide_preedit_text()` 把 textarea
清空，整条上屏文本就没了。拆成两条时，后一条落在下一回合，反而逃过清空——所以
「只剩冒号」。
"""

from __future__ import annotations

import unittest

from auri.panel import protocol as panel_proto
from test_commit_ordering import _Frame, _renderer_with_panel


class CommitAfterPreeditClearTests(unittest.TestCase):
    def _record(self, renderer, engine) -> list[str]:
        order: list[str] = []
        engine.commit_text = lambda text: order.append(f"commit:{text.get_text()}")
        engine.hide_preedit_text = lambda: order.append("hide")
        engine.update_preedit_text = lambda *a, **k: order.append("update")
        return order

    def test_full_commit_does_not_touch_host_preedit_afterwards(self) -> None:
        renderer, engine, _client = _renderer_with_panel()
        order = self._record(renderer, engine)

        renderer.apply_input_frame(_Frame(preedit="nihao"))
        order.clear()

        renderer.apply_input_frame(_Frame(commit="你好："))

        self.assertEqual(
            order,
            ["commit:你好："],
            f"只允许一条 commit，之后不得再发宿主 preedit 更新，实际: {order}",
        )
        self.assertIsNone(renderer._pending_commit, "不得留延迟待提交")

    def test_full_commit_is_single_and_immediate(self) -> None:
        renderer, engine, _client = _renderer_with_panel()
        renderer.apply_input_frame(_Frame(commit="你好："))
        self.assertEqual(engine.commits, ["你好："], "一条完整 commit，立即送达")
        self.assertIsNone(renderer._pending_commit)


    def test_fifth_code_commit_keeps_residual_preedit(self) -> None:
        """P6 五码顶字：同帧 commit + 新 preedit 走 remaining 分支，第 5 码不被清掉。"""
        renderer, engine, client = _renderer_with_panel()
        renderer.apply_input_frame(_Frame(preedit="aaaa"))
        renderer.apply_input_frame(_Frame(commit="工", preedit="a"))

        self.assertEqual(engine.commits, ["工"], "顶字只上屏一次首选")
        self.assertTrue(renderer.clause_residual_armed(), "残部仍在组合，需挡上屏回声")
        shows = client.of(panel_proto.Show)
        self.assertTrue(shows, "顶字后的新组合应发布面板帧")
        self.assertEqual(
            shows[-1].preedit,
            panel_proto.Preedit("a", 1),
            "第 5 码必须留在 preedit，不能被 arm_clause_residual 清掉",
        )

    def test_panel_state_is_cleared_without_host_calls(self) -> None:
        renderer, engine, _client = _renderer_with_panel()
        order = self._record(renderer, engine)
        renderer.apply_input_frame(_Frame(preedit="nihao"))
        order.clear()

        renderer.apply_input_frame(_Frame(commit="你好："))

        self.assertEqual([o for o in order if o != "commit:你好："], [])
        self.assertIsNone(renderer._panel_preedit, "面板组合串要清掉")

    def test_full_commit_skips_host_clear_even_when_host_was_writing(self) -> None:
        """宿主曾写入 preedit 时，全量 commit 后仍不得 hide/update 空串。

        Caps flush 强制 replace 空投影；旧逻辑在 ``_emit_commit`` 后因
        ``_pending_commit is None`` 再走 ``clear_preedit_on_ibus``，会把刚上屏
        的确认前缀在 xterm.js 里清掉。
        """
        renderer, engine, _client = _renderer_with_panel()
        renderer._host_preedit = True
        renderer._host_suppressed = False
        order = self._record(renderer, engine)

        renderer.apply_input_frame(_Frame(commit="你好"))

        self.assertEqual(
            order,
            ["commit:你好"],
            f"全量 commit 后不得再碰宿主 preedit，实际: {order}",
        )


if __name__ == "__main__":
    unittest.main()
