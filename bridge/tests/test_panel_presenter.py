#!/usr/bin/env python3
"""CandidatePresenter：组合周期 epoch、锚点、去重与跨引擎归属（ui-native-panel §6.1）。"""

from __future__ import annotations

import os
import unittest

from auri.adapters.platform_mapping import is_secret_purpose
from auri.panel import protocol as p
from auri.panel.anchor import coord_space_for_client, valid_caret
from auri.panel.presenter import (
    CandidateItem,
    CandidatePresenter,
    boundary_edge,
    focus_edge,
    paginate,
)
from panel_fakes import FakePanelClient, fake_presenter

ITEMS = [CandidateItem(t, str(i + 1)) for i, t in enumerate(["江苏省", "江苏", "将"])]


class PaginateTests(unittest.TestCase):
    def test_slices_and_clamps(self) -> None:
        self.assertEqual(paginate(12, 0, 5), (0, 5, 0, 3))
        self.assertEqual(paginate(12, 2, 5), (10, 12, 2, 3))
        self.assertEqual(paginate(12, 7, 5), (10, 12, 2, 3))
        self.assertEqual(paginate(12, -1, 5), (0, 5, 0, 3))

    def test_unknown_page_size_is_single_bounded_page(self) -> None:
        self.assertEqual(paginate(3, 0, 0), (0, 3, 0, 1))
        self.assertEqual(paginate(40, 0, 0), (0, 10, 0, 4))
        self.assertEqual(paginate(0, 0, 0), (0, 0, 0, 1))


class AnchorSourceTests(unittest.TestCase):
    def test_placeholder_caret_is_invalid(self) -> None:
        self.assertFalse(valid_caret(0, 0, 0, 0))
        self.assertFalse(valid_caret(10, 10, -1, 18))
        self.assertTrue(valid_caret(0, 0, 2, 18))
        self.assertTrue(valid_caret(-1920, 232, 0, 18))

    def test_out_of_x11_range_caret_is_invalid(self) -> None:
        self.assertFalse(valid_caret(40000, 10, 2, 18))
        self.assertFalse(valid_caret(10, -40000, 2, 18))
        self.assertFalse(valid_caret(10, 10, 2, 70000))
        self.assertTrue(valid_caret(32767, -32768, 0, 18))

    def test_client_name_selects_coordinate_space(self) -> None:
        cases = {
            "gnome-shell": p.COORD_LOGICAL,
            "gtk3-im:gedit": p.COORD_X11_ROOT,
            "gtk4-im:org.gnome.TextEditor": p.COORD_X11_ROOT,
            "gtk-im:firefox": p.COORD_X11_ROOT,
            "xim": p.COORD_X11_ROOT,
            "QIBusInputContext": p.COORD_X11_ROOT,
        }
        for client, space in cases.items():
            for session in ("wayland", "x11"):
                with self.subTest(client=client, session=session):
                    self.assertEqual(coord_space_for_client(client, session), space)

    def test_unknown_client_is_unresolved(self) -> None:
        """会话类型不得单独推断坐标系（RFC §7.2）。"""
        with self.assertLogs("auri.panel.anchor", "INFO"):
            self.assertIsNone(coord_space_for_client("", "wayland"))
        with self.assertLogs("auri.panel.anchor", "INFO"):
            self.assertIsNone(coord_space_for_client("emacs", "x11"))
        with self.assertLogs("auri.panel.anchor", "INFO"):
            self.assertIsNone(coord_space_for_client("emacs", "wayland"))

    def test_secret_purposes(self) -> None:
        self.assertTrue(is_secret_purpose(8))
        self.assertTrue(is_secret_purpose(9))
        self.assertFalse(is_secret_purpose(0))
        self.assertFalse(is_secret_purpose(6))


class PresenterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.selected: list[int] = []
        self.paged: list[int] = []
        self.presenter, self.client = fake_presenter(self.selected, self.paged)
        # 默认已验证 X11 路径 client，避免绝对 caret 因未知空间走 HUD。
        self.presenter.set_focus_client("gtk3-im:test")

    def test_composition_start_anchors_before_show(self) -> None:
        self.presenter.set_caret(100, 200, 2, 18)
        self.assertEqual(self.client.sent, [], "隐藏时 caret 只缓存")
        self.presenter.present(candidates=ITEMS, highlight=0, aux="jiang'su'sheng")
        anchor, show = self.client.sent
        assert isinstance(anchor, p.SetAnchor), "锚点必须先于 Show"
        assert isinstance(show, p.Show)
        self.assertEqual(anchor.rect, p.Rect(100, 200, 2, 18))
        self.assertEqual(anchor.quality, p.QUALITY_COMPOSITION)
        self.assertEqual(show.epoch, anchor.epoch)
        self.assertEqual([c.text for c in show.candidates], ["江苏省", "江苏", "将"])

    def test_identical_frame_is_not_resent(self) -> None:
        self.presenter.set_caret(1, 1, 2, 18)
        self.presenter.present(candidates=ITEMS, highlight=0)
        self.presenter.present(candidates=ITEMS, highlight=0)
        self.assertEqual(len(self.client.of(p.Show)), 1)
        self.presenter.present(candidates=ITEMS, highlight=1)
        shows = self.client.of(p.Show)
        self.assertEqual(len(shows), 2)
        self.assertLess(shows[0].frame_id, shows[1].frame_id, "frame_id 严格递增")

    def test_caret_moves_within_cycle_keep_frozen_anchor(self) -> None:
        with self.assertLogs("auri.panel.presenter", "INFO") as cm:
            self.presenter.set_caret(1, 1, 2, 18)
            self.presenter.present(candidates=ITEMS)
        self.assertIn("ANCHOR_LOCKED", "\n".join(cm.output))
        epoch = self.presenter.epoch
        self.presenter.set_caret(1, 1, 2, 18)
        self.presenter.set_caret(1, 41, 2, 18)  # preedit 内光标 / 宿主 caret 右移
        anchors = self.client.of(p.SetAnchor)
        self.assertEqual(len(anchors), 1, "组合内宿主 caret 变化不得带动锚点")
        self.assertEqual(anchors[0].epoch, epoch)
        self.assertEqual(anchors[0].rect, p.Rect(1, 1, 2, 18))

    def test_new_cycle_gets_new_epoch(self) -> None:
        self.presenter.set_caret(1, 1, 2, 18)
        self.presenter.present(candidates=ITEMS)
        first = self.presenter.epoch
        self.presenter.present(candidates=[])
        self.assertFalse(self.client.visible)
        self.presenter.present(candidates=ITEMS)
        self.assertGreater(self.presenter.epoch, first)
        self.assertEqual(self.client.of(p.SetAnchor)[-1].epoch, self.presenter.epoch)

    def test_missing_caret_falls_back_without_root_anchor(self) -> None:
        self.presenter.set_caret(0, 0, 0, 0)
        self.presenter.present(candidates=ITEMS)
        anchor = self.client.of(p.SetAnchor)[-1]
        self.assertEqual(anchor.quality, p.QUALITY_NONE)
        self.assertEqual(anchor.rect, p.Rect())
        self.assertEqual(anchor.coord_space, p.HUD_PLACEHOLDER_COORD)
        self.assertEqual(anchor.scale, p.HUD_PLACEHOLDER_SCALE)

    def test_relative_caret_never_sent_as_root_anchor(self) -> None:
        from auri.panel.anchor import CARET_RELATIVE

        self.presenter.set_caret_relative(12, 34, 2, 18)
        self.assertEqual(self.presenter.caret_kind, CARET_RELATIVE)
        self.presenter.present(candidates=ITEMS)
        anchor = self.client.of(p.SetAnchor)[-1]
        self.assertEqual(anchor.quality, p.QUALITY_NONE)
        self.assertEqual(anchor.rect, p.Rect(), "相对矩形不得写入 SetAnchor")
        self.assertEqual(anchor.coord_space, p.HUD_PLACEHOLDER_COORD)
        self.assertEqual(anchor.scale, p.HUD_PLACEHOLDER_SCALE)

    def test_h0_rejects_late_root_after_hud(self) -> None:
        """H0：quality=2 决策后本 epoch 不得再升级为锚定（RFC R2.3.1）。"""
        self.presenter.set_caret_relative(12, 34, 2, 18)
        self.presenter.present(candidates=ITEMS)
        self.assertEqual(self.client.of(p.SetAnchor)[-1].quality, p.QUALITY_NONE)
        n = len(self.client.of(p.SetAnchor))
        self.presenter.set_caret(100, 200, 2, 18)
        self.presenter.apply_surface_origin(self.presenter._focus_client, (50, 60))
        self.assertEqual(len(self.client.of(p.SetAnchor)), n, "迟到根锚点不得升级 HUD")
        self.assertEqual(self.client.of(p.SetAnchor)[-1].quality, p.QUALITY_NONE)

    def test_symbol_pad_anchors_at_the_current_caret_not_the_last_composition(
        self,
    ) -> None:
        self.presenter.set_caret(10, 20, 2, 18)
        self.presenter.present(candidates=ITEMS)
        self.presenter.present(candidates=[])
        composed = self.presenter.epoch
        self.presenter.set_caret(300, 400, 2, 18)  # 光标挪到别处，没有组合
        self.presenter.anchor_symbol_pad()
        anchor = self.client.of(p.SetAnchor)[-1]
        self.assertEqual(anchor.rect, p.Rect(300, 400, 2, 18))
        self.assertEqual(anchor.quality, p.QUALITY_COMPOSITION)
        self.assertGreater(anchor.epoch, composed, "新 epoch：面板重置粘滞定位")

    def test_symbol_pad_anchor_stays_while_symbols_commit(self) -> None:
        self.presenter.set_caret(300, 400, 2, 18)
        self.presenter.anchor_symbol_pad()
        n = len(self.client.of(p.SetAnchor))
        self.presenter.set_caret(318, 400, 2, 18)  # 上屏后光标右移
        self.assertEqual(len(self.client.of(p.SetAnchor)), n, "面板不得跟着光标跳")

    def test_composition_after_symbol_pad_opens_its_own_epoch(self) -> None:
        self.presenter.set_caret(300, 400, 2, 18)
        self.presenter.anchor_symbol_pad()
        pad_epoch = self.presenter.epoch
        self.presenter.set_caret(340, 400, 2, 18)
        self.presenter.present(candidates=ITEMS)
        anchor = self.client.of(p.SetAnchor)[-1]
        self.assertGreater(anchor.epoch, pad_epoch)
        self.assertEqual(anchor.rect, p.Rect(340, 400, 2, 18))
        self.assertEqual(self.client.last_show.epoch, anchor.epoch)

    def test_symbol_pad_without_caret_falls_back_to_hud(self) -> None:
        self.presenter.anchor_symbol_pad()
        self.assertEqual(self.client.of(p.SetAnchor)[-1].quality, p.QUALITY_NONE)

    def test_symbol_pad_hides_lingering_candidates_first(self) -> None:
        self.presenter.set_caret(10, 20, 2, 18)
        self.presenter.present(
            candidates=[], suggestions=["联想", None, None, None, None]
        )
        self.presenter.set_caret(30, 20, 2, 18)
        self.presenter.anchor_symbol_pad()
        self.assertFalse(self.client.visible)
        self.assertIsInstance(self.client.sent[-1], p.SetAnchor, "先 Hide 再给面板锚点")

    def test_secret_field_sends_no_symbol_pad_anchor(self) -> None:
        self.presenter.set_secret(True)
        self.presenter.set_caret(300, 400, 2, 18)
        self.presenter.anchor_symbol_pad()
        self.assertEqual(self.client.of(p.SetAnchor), [])

    def test_aux_only_frame_is_shown(self) -> None:
        self.presenter.present(candidates=[], aux="→ 泥")
        self.assertEqual(self.client.last_show.aux, "→ 泥")
        self.assertEqual(self.client.last_show.candidates, ())
        self.assertEqual(self.client.last_show.suggestions[0], "→ 泥")

    def test_present_suggestions_keeps_empty_slots(self) -> None:
        self.presenter.present(
            candidates=ITEMS,
            suggestions=["甲", None, "乙", None, None],
        )
        show = self.client.last_show
        self.assertEqual(show.suggestions, ("甲", None, "乙", None, None))
        self.assertEqual(show.aux, "甲")

    def test_out_of_range_highlight_is_none(self) -> None:
        self.presenter.present(candidates=ITEMS, highlight=7)
        self.assertEqual(self.client.last_show.highlight, -1)

    def test_panel_actions_reach_callbacks(self) -> None:
        self.presenter.on_user_select(2)
        self.presenter.on_user_page(-1)
        self.assertEqual((self.selected, self.paged), ([2], [-1]))
        suggested: list[int] = []
        self.presenter._on_select_suggestion = suggested.append
        self.presenter.on_user_select_suggestion(2)
        self.assertEqual(suggested, [2])

    def test_focus_client_tags_anchor_coordinate_space(self) -> None:
        self.presenter.set_focus_client("gnome-shell")
        self.presenter.set_caret(1950, 300, 2, 18)
        self.presenter.present(candidates=ITEMS)
        self.assertEqual(self.client.of(p.SetAnchor)[-1].coord_space, p.COORD_LOGICAL)
        self.presenter.hide()
        self.presenter.set_focus_client("gtk3-im:gedit")
        self.presenter.set_caret(100, 200, 2, 18)
        self.presenter.present(candidates=ITEMS)
        self.assertEqual(self.client.of(p.SetAnchor)[-1].coord_space, p.COORD_X11_ROOT)

    def test_focus_change_drops_previous_host_caret(self) -> None:
        self.presenter.set_caret(100, 200, 2, 18)
        self.presenter.set_focus_client("gnome-shell")
        self.presenter.present(candidates=ITEMS)
        anchor = self.client.of(p.SetAnchor)[-1]
        self.assertEqual(
            anchor.quality, p.QUALITY_NONE, "上一宿主的 caret 不得用于新焦点"
        )
        n = len(self.client.of(p.SetAnchor))
        self.presenter.set_caret(640, 480, 2, 18)
        self.assertEqual(
            len(self.client.of(p.SetAnchor)),
            n,
            "H0：本 epoch HUD 后不得用新 caret 升级",
        )
        self.assertEqual(self.client.of(p.SetAnchor)[-1].quality, p.QUALITY_NONE)

    def test_caret_before_present_locks_first_anchor(self) -> None:
        """caret 在首次 present 前就绪 → quality=0 FirstLocked，非 HUD。"""
        self.presenter.set_focus_client("gnome-shell")
        self.presenter.set_caret(640, 480, 2, 18)
        self.presenter.present(candidates=ITEMS)
        anchor = self.client.of(p.SetAnchor)[-1]
        self.assertEqual(
            (anchor.rect, anchor.quality),
            (p.Rect(640, 480, 2, 18), p.QUALITY_COMPOSITION),
        )

    def test_switch_back_does_not_restore_absolute_caret(self) -> None:
        """绝对光标不记忆：窗口移动后根坐标会失效。"""
        from auri.panel.anchor import CARET_ABSOLUTE, CARET_NONE

        presenter, _client = fake_presenter()
        presenter.set_focus_client("gnome-shell")
        presenter.set_caret(322, 936, 0, 16)
        self.assertEqual(presenter.caret_kind, CARET_ABSOLUTE)
        presenter.set_focus_client("gtk3-im:qoder-cn")
        presenter.set_focus_client("gnome-shell")
        self.assertEqual(presenter.caret_kind, CARET_NONE)

    def test_same_client_refocus_preserves_caret(self) -> None:
        """同 focus token 重聚焦不得清掉已回放的光标。"""
        from auri.panel.anchor import CARET_NONE, CARET_RELATIVE

        presenter, _client = fake_presenter()
        presenter.set_focus_client("gtk3-im:gnome-terminal-server")
        presenter.set_caret_relative(211, 48, 10, 26)
        self.assertEqual(presenter.caret_kind, CARET_RELATIVE)
        caret_rect = presenter._caret
        assert caret_rect is not None
        self.assertEqual((caret_rect.x, caret_rect.y), (211, 48))
        # 同一 token 再次 focus in——不得丢弃 caret。
        presenter.set_focus_client("gtk3-im:gnome-terminal-server")
        self.assertEqual(presenter.caret_kind, CARET_RELATIVE)
        caret_rect = presenter._caret
        assert caret_rect is not None
        self.assertEqual((caret_rect.x, caret_rect.y), (211, 48))
        # 切到别的 client 才丢弃。
        presenter.set_focus_client("gtk3-im:qoder-cn")
        self.assertEqual(presenter.caret_kind, CARET_NONE)

    def test_same_client_different_path_clears_caret(self) -> None:
        """同 client 异 path = token 变，caret/origin 必清。"""
        from auri.panel.anchor import CARET_NONE, CARET_RELATIVE

        presenter, _client = fake_presenter()
        presenter.set_focus_client(
            "gtk3-im:gnome-terminal-server",
            "/org/freedesktop/IBus/InputContext_6",
        )
        presenter.set_caret_relative(211, 48, 10, 26)
        presenter._anchor_origin = (10, 20)
        self.assertEqual(presenter.caret_kind, CARET_RELATIVE)
        presenter.set_focus_client(
            "gtk3-im:gnome-terminal-server",
            "/org/freedesktop/IBus/InputContext_13",
        )
        self.assertEqual(presenter.caret_kind, CARET_NONE)
        self.assertIsNone(presenter._anchor_origin)

    def test_clear_all_only_on_token_change(self) -> None:
        """clear_all 仅 (client, path) 令牌变时调用。"""
        from unittest.mock import patch

        presenter, _client = fake_presenter()
        with patch("auri.adapters.caret_root.clear_all") as clear:
            presenter.set_focus_client("gtk3-im:term", "/ic/1")
            self.assertEqual(clear.call_count, 1)
            presenter.set_focus_client("gtk3-im:term", "/ic/1")
            self.assertEqual(clear.call_count, 1)
            presenter.set_focus_client("gtk3-im:term", "/ic/2")
            self.assertEqual(clear.call_count, 2)

    def test_unknown_client_absolute_caret_does_not_guess_space(self) -> None:
        """未知 client 的绝对 caret 不得标 L/X 发出（RFC §7.2）。"""
        self.presenter.set_focus_client("emacs")
        self.presenter.set_caret(640, 480, 2, 18)
        self.presenter.present(candidates=ITEMS)
        anchor = self.client.of(p.SetAnchor)[-1]
        self.assertEqual(anchor.quality, p.QUALITY_NONE)
        self.assertEqual(anchor.coord_space, p.HUD_PLACEHOLDER_COORD)

    def test_secret_input_never_shows(self) -> None:
        self.presenter.set_caret(100, 200, 2, 18)
        self.presenter.present(candidates=ITEMS)
        self.presenter.set_secret(True)
        self.assertFalse(self.client.visible)
        shows = len(self.client.of(p.Show))
        self.presenter.present(candidates=ITEMS, aux="mima")
        self.assertEqual(len(self.client.of(p.Show)), shows)
        self.presenter.set_secret(False)
        self.presenter.present(candidates=ITEMS)
        self.assertTrue(self.client.visible)


class Req1AnchorTests(unittest.TestCase):
    """REQ-1：组合内编辑不动锚点；窗口移动经 Surface 原点增量跟随。"""

    def setUp(self) -> None:
        self.presenter, self.client = fake_presenter()
        self.presenter.set_focus_client("gtk3-im:gedit")
        self.presenter.set_caret(300, 400, 2, 18)

    def _edit(self, preedit: str, cursor: int, cands: list[str]) -> None:
        self.presenter.present(
            candidates=[CandidateItem(t) for t in cands],
            highlight=0,
            preedit=p.Preedit(preedit, cursor),
        )

    def test_preedit_edits_keep_one_anchor(self) -> None:
        # AC-1 光标 ni|hao → n|ihao；AC-2 插入 x；AC-3 退格；AC-4 Ctrl+→ 跳尾。
        self._edit("nihao", 2, ["你好", "拟好"])
        self.presenter.set_caret(312, 400, 2, 18)  # 真实光标右移 → 宿主 caret 变
        self._edit("nihao", 1, ["你好", "拟好"])
        self.presenter.set_caret(306, 400, 2, 18)
        self._edit("nixhao", 3, ["你"])
        self._edit("nhao", 1, ["那好"])
        self._edit("nhao", 4, ["那好", "南好"])
        anchors = self.client.of(p.SetAnchor)
        self.assertEqual(len(anchors), 1)
        self.assertEqual(anchors[0].rect, p.Rect(300, 400, 2, 18))
        self.assertEqual({s.epoch for s in self.client.of(p.Show)}, {anchors[0].epoch})

    def test_session_lock_ignores_origin_and_caret_motion(self) -> None:
        origin = {"xy": (1000, 800)}

        def resolve_origin(_client: str):
            return origin["xy"]

        presenter, client = fake_presenter()
        presenter._resolve_surface_origin = resolve_origin
        presenter.set_focus_client("gtk3-im:gedit")
        presenter.set_caret_relative(20, 40, 2, 18)
        presenter.present(candidates=[CandidateItem("你好")])
        epoch = presenter.epoch
        self.assertEqual(client.of(p.SetAnchor)[-1].rect, p.Rect(1020, 830, 2, 18))
        origin["xy"] = (1100, 850)
        presenter.set_caret_relative(80, 40, 2, 18)
        self.assertFalse(presenter.poll_relative_origin())
        anchors = client.of(p.SetAnchor)
        self.assertEqual(len(anchors), 1)
        self.assertEqual(anchors[-1].rect, p.Rect(1020, 830, 2, 18))
        self.assertEqual(anchors[-1].epoch, epoch)

    def test_commit_ends_cycle_and_next_composition_reanchors(self) -> None:
        self._edit("nihao", 5, ["你好"])
        first = self.presenter.epoch
        self.presenter.present(candidates=[])  # 上屏
        self.presenter.set_caret(330, 400, 2, 18)
        self._edit("n", 1, ["你"])
        anchor = self.client.of(p.SetAnchor)[-1]
        self.assertGreater(anchor.epoch, first)
        self.assertEqual(anchor.rect, p.Rect(330, 400, 2, 18))

    def test_missing_caret_degrades_without_crash(self) -> None:
        # AC-9：宿主从未上报 caret（如原生 Wayland GTK 走相对坐标路径）。
        presenter, client = fake_presenter()
        presenter.set_focus_client("gtk4-im:app")
        presenter.present(candidates=ITEMS)
        self.assertEqual(client.of(p.SetAnchor)[-1].quality, p.QUALITY_NONE)
        self.assertTrue(client.visible)


class W0WaitTests(unittest.TestCase):
    """W0：首次显示前有界等待已有异步结果（RFC R2.3.1）。"""

    def test_origin_during_w0_locks_before_show(self) -> None:
        timers: list = []

        def schedule(_ms: int, cb) -> int:
            timers.append(cb)
            return 1

        def cancel(_sid: int) -> None:
            timers.clear()

        origin: dict[str, tuple[int, int] | None] = {"xy": None}

        def resolve(_c: str):
            return origin["xy"]

        presenter, client = fake_presenter(
            w0_wait_ms=500,
            schedule_timeout=schedule,
            cancel_timeout=cancel,
            resolve_surface_origin=resolve,
        )
        presenter.set_focus_client("gtk3-im:app")
        presenter.set_caret_relative(10, 20, 2, 18)
        presenter.present(candidates=ITEMS)
        self.assertTrue(presenter.w0_active)
        self.assertEqual(client.of(p.Show), [])
        self.assertEqual(client.of(p.SetAnchor), [])
        origin["xy"] = (100, 200)
        presenter.apply_surface_origin("gtk3-im:app", (100, 200))
        self.assertFalse(presenter.w0_active)
        self.assertEqual(client.of(p.SetAnchor)[-1].quality, p.QUALITY_COMPOSITION)
        self.assertEqual(client.of(p.SetAnchor)[-1].rect, p.Rect(110, 210, 2, 18))
        self.assertTrue(client.visible)
        self.assertEqual(timers, [])

    def test_w0_retries_stage_caret_after_cold_failure(self) -> None:
        """CaretRoot 首次 StageCaret 失败时，W0 内重试而不是等超时落 HUD。"""
        from auri.adapters.caret_root import (
            set_owned_for_tests,
            set_stage_caret_for_tests,
        )

        calls = {"n": 0, "fail_until": 10}

        def stage(x, y, _w, h, _may_be_global):
            calls["n"] += 1
            if calls["n"] <= calls["fail_until"]:
                return None
            return (x + 1000, y + 900, 0, h)

        timers: list = []

        def schedule(_ms: int, cb) -> int:
            timers.append(cb)
            return 1

        def cancel(_sid: int) -> None:
            timers.clear()

        set_owned_for_tests(True)
        set_stage_caret_for_tests(stage)
        try:
            presenter, client = fake_presenter(
                w0_wait_ms=500,
                schedule_timeout=schedule,
                cancel_timeout=cancel,
            )
            presenter.set_focus_client("gtk3-im:gnome-terminal-server")
            presenter.set_caret_relative(10, 20, 2, 18)
            presenter.present(candidates=ITEMS)
            self.assertTrue(presenter.w0_active)
            # 模拟 CaretRoot 在 W0 内恢复：下一次重试成功。
            calls["fail_until"] = calls["n"]
            self.assertFalse(presenter._retry_w0_stage())
            self.assertFalse(presenter.w0_active)
            anchor = client.of(p.SetAnchor)[-1]
            self.assertEqual(anchor.quality, p.QUALITY_COMPOSITION)
            self.assertEqual(anchor.rect, p.Rect(1010, 920, 0, 18))
        finally:
            set_stage_caret_for_tests(None)
            set_owned_for_tests(None)

    def test_w0_timeout_goes_h0_without_late_upgrade(self) -> None:
        timers: list = []

        def schedule(_ms: int, cb) -> int:
            timers.append(cb)
            return 1

        def cancel(_sid: int) -> None:
            timers.clear()

        presenter, client = fake_presenter(
            w0_wait_ms=500,
            schedule_timeout=schedule,
            cancel_timeout=cancel,
        )
        presenter.set_focus_client("gtk3-im:app")
        presenter.set_caret_relative(10, 20, 2, 18)
        presenter.present(candidates=ITEMS)
        self.assertTrue(presenter.w0_active)
        self.assertEqual(len(timers), 1)
        timers[0]()
        self.assertFalse(presenter.w0_active)
        self.assertEqual(client.of(p.SetAnchor)[-1].quality, p.QUALITY_NONE)
        self.assertTrue(client.visible)
        n = len(client.of(p.SetAnchor))
        presenter.apply_surface_origin("gtk3-im:app", (100, 200))
        self.assertEqual(len(client.of(p.SetAnchor)), n, "H0 后迟到 Origin 不得升级")

    def test_stale_origin_client_not_combined(self) -> None:
        presenter, client = fake_presenter(w0_wait_ms=0)
        presenter.set_focus_client("gtk3-im:a")
        presenter.set_caret_relative(5, 5, 2, 18)
        presenter._anchor_origin = (100, 100)
        presenter._origin_client = "gtk3-im:b"  # 与当前焦点不一致
        presenter.present(candidates=ITEMS)
        self.assertEqual(client.of(p.SetAnchor)[-1].quality, p.QUALITY_NONE)

    def test_origin_cached_before_present_locks_without_hud(self) -> None:
        """focus sniff / warm 已写入 Origin → present 直接 FirstLocked，不进 HUD。"""
        presenter, client = fake_presenter(
            w0_wait_ms=500,
            resolve_surface_origin=lambda _c: (100, 200),
        )
        presenter.set_focus_client("gtk4-im:gnome-text-editor")
        presenter.set_caret_relative(10, 20, 2, 18)
        presenter.present(candidates=ITEMS)
        self.assertFalse(presenter.w0_active)
        self.assertEqual(client.of(p.SetAnchor)[-1].quality, p.QUALITY_COMPOSITION)
        self.assertEqual(client.of(p.SetAnchor)[-1].rect, p.Rect(110, 210, 2, 18))
        self.assertTrue(client.visible)

    def test_scrolled_caret_past_the_window_is_not_clamped(self) -> None:
        """超出窗口的相对 y 保持原值。夹进窗口底边会偏离 GTK 报出的光标。"""
        presenter, client = fake_presenter(w0_wait_ms=0)
        presenter.set_focus_client("gtk4-im:gnome-text-editor")
        presenter.set_caret_relative(6, 563, 0, 22)
        presenter._anchor_origin = (837, 413)
        presenter._origin_client = "gtk4-im:gnome-text-editor"
        presenter.present(candidates=ITEMS)
        # 413+563-10（行高下偏），不再收成窗口底边
        self.assertEqual(client.of(p.SetAnchor)[-1].rect, p.Rect(843, 966, 0, 22))

    def test_non_gtk_relative_client_prefetches_origin(self) -> None:
        """非 gtk-im 相对 caret 宿主同样预取 Origin 缓存。"""
        hits: list[str] = []

        def resolve(c: str):
            hits.append(c)
            return (50, 60)

        presenter, client = fake_presenter(
            w0_wait_ms=0,
            resolve_surface_origin=resolve,
        )
        presenter.set_focus_client("QIBusInputContext")
        presenter.set_caret_relative(5, 7, 2, 18)
        self.assertEqual(hits, ["QIBusInputContext"])
        presenter.present(candidates=ITEMS)
        self.assertEqual(client.of(p.SetAnchor)[-1].quality, p.QUALITY_COMPOSITION)
        self.assertEqual(client.of(p.SetAnchor)[-1].rect, p.Rect(55, 57, 2, 18))

    def test_w0_nudge_picks_up_resolver_cache(self) -> None:
        """W0 arm 时 resolver 已有缓存 → nudge 后锁定（模拟 sniff 刚好落盘）。"""
        origin: dict[str, tuple[int, int] | None] = {"xy": None}

        def resolve(_c: str):
            return origin["xy"]

        timers: list = []

        def schedule(_ms: int, cb) -> int:
            timers.append(cb)
            return 1

        def cancel(_sid: int) -> None:
            timers.clear()

        presenter, client = fake_presenter(
            w0_wait_ms=500,
            schedule_timeout=schedule,
            cancel_timeout=cancel,
            resolve_surface_origin=resolve,
        )
        presenter.set_focus_client("gtk3-im:app")
        presenter.set_caret_relative(10, 20, 2, 18)
        # present 前缓存仍空 → 进入 W0；随后缓存就绪再 arm 路径外 apply。
        presenter.present(candidates=ITEMS)
        self.assertTrue(presenter.w0_active)
        origin["xy"] = (100, 200)
        # 模拟 idle nudge：只读缓存。
        presenter._nudge_cached_origin()
        self.assertTrue(presenter._try_finish_w0())
        self.assertEqual(client.of(p.SetAnchor)[-1].quality, p.QUALITY_COMPOSITION)
        self.assertEqual(client.of(p.SetAnchor)[-1].rect, p.Rect(110, 210, 2, 18))

    def test_w0_timeout_upgrades_fallback_with_real_stage_caret(self) -> None:
        """W0 超时后窗口降级点已唤醒 StageCaret；立即用真实 caret 升级，不等提交。"""
        from auri.adapters.caret_root import (
            set_owned_for_tests,
            set_stage_caret_for_tests,
        )

        state = {"fallback": False}

        def stage(x, y, _w, h, _may_be_global):
            if x == 48:  # WINDOW_FALLBACK_X
                state["fallback"] = True
                return (1968, 304, 0, h)
            if state["fallback"]:
                return (x + 1000, y + 900, 0, h)
            return None

        timers: list = []

        def schedule(_ms: int, cb) -> int:
            timers.append(cb)
            return 1

        def cancel(_sid: int) -> None:
            timers.clear()

        set_owned_for_tests(True)
        set_stage_caret_for_tests(stage)
        try:
            presenter, client = fake_presenter(
                w0_wait_ms=300,
                schedule_timeout=schedule,
                cancel_timeout=cancel,
            )
            presenter.set_focus_client("gtk3-im:gnome-terminal-server")
            presenter.set_caret_relative(10, 20, 2, 18)
            presenter.present(candidates=ITEMS)
            self.assertTrue(presenter.w0_active)
            # 最后一个是 W0 deadline；触发后先窗口降级，再用真实 caret 升级。
            timers[-1]()
            anchor = client.of(p.SetAnchor)[-1]
            self.assertEqual(anchor.quality, p.QUALITY_COMPOSITION)
            self.assertEqual(anchor.rect, p.Rect(1010, 920, 0, 18))
        finally:
            set_stage_caret_for_tests(None)
            set_owned_for_tests(None)

    def test_w0_locks_via_caret_fallback_when_origin_rejected(self) -> None:
        """Origin 不可用（如 Wayland 小 frame）时，焦点 SCREEN caret 回退锁锚。"""
        caret: dict[str, tuple[int, int, int, int] | None] = {"rect": None}

        def resolve_origin(_c: str):
            return None

        def resolve_caret(_c: str):
            return caret["rect"]

        timers: list = []

        def schedule(_ms: int, cb) -> int:
            timers.append(cb)
            return 1

        def cancel(_sid: int) -> None:
            timers.clear()

        presenter, client = fake_presenter(
            w0_wait_ms=500,
            schedule_timeout=schedule,
            cancel_timeout=cancel,
            resolve_surface_origin=resolve_origin,
            resolve_caret_rect=resolve_caret,
        )
        presenter.set_focus_client("gtk4-im:gnome-text-editor")
        presenter.set_caret_relative(10, 20, 2, 18)
        presenter.present(candidates=ITEMS)
        self.assertTrue(presenter.w0_active)
        caret["rect"] = (640, 480, 2, 18)
        presenter._nudge_cached_origin(probe_caret=True)
        self.assertTrue(presenter._try_finish_w0())
        anchor = client.of(p.SetAnchor)[-1]
        self.assertEqual(anchor.quality, p.QUALITY_COMPOSITION)
        self.assertEqual(anchor.rect, p.Rect(640, 480, 2, 18))
        self.assertEqual(anchor.coord_space, p.COORD_X11_ROOT)

    def test_w0_locks_when_origin_arrives_on_refresh_peek(self) -> None:
        """W0 arm idle refresh：缓存空 → 焦点 frame 重读得到主窗 Origin。"""
        origin: dict[str, tuple[int, int] | None] = {"xy": None}
        refresh_calls = {"n": 0}

        def resolve(_c: str):
            return origin["xy"]

        def refresh(_c: str):
            refresh_calls["n"] += 1
            origin["xy"] = (0, 0)
            return origin["xy"]

        timers: list = []

        def schedule(_ms: int, cb) -> int:
            timers.append(cb)
            return 1

        def cancel(_sid: int) -> None:
            timers.clear()

        presenter, client = fake_presenter(
            w0_wait_ms=500,
            schedule_timeout=schedule,
            cancel_timeout=cancel,
            resolve_surface_origin=resolve,
            refresh_surface_origin=refresh,
        )
        presenter.set_focus_client("gtk4-im:gnome-text-editor")
        presenter.set_caret_relative(420, 360, 0, 22)
        presenter.present(candidates=ITEMS)
        # schedule_timeout 路径在 arm 内同步 refresh 一次并锁定。
        self.assertEqual(refresh_calls["n"], 1)
        self.assertFalse(presenter.w0_active)
        anchor = client.of(p.SetAnchor)[-1]
        self.assertEqual(anchor.quality, p.QUALITY_COMPOSITION)
        # as_preedit_anchor：h=22>8 → y 上移 10
        self.assertEqual(anchor.rect, p.Rect(420, 350, 0, 22))

    def test_w0_outcome_log_is_machine_parseable(self) -> None:
        """W0_OUTCOME 行供 analyze-w0-latency.py 解析。"""
        with self.assertLogs("auri.panel.presenter", level="INFO") as cm:
            presenter, client = fake_presenter(w0_wait_ms=0)
            presenter.set_focus_client("gtk3-im:app")
            presenter.set_caret_relative(10, 20, 2, 18)
            presenter.present(candidates=ITEMS)
        self.assertEqual(client.of(p.SetAnchor)[-1].quality, p.QUALITY_NONE)
        joined = "\n".join(cm.output)
        self.assertIn("W0_STARTED", joined)
        self.assertRegex(
            joined,
            r"W0_OUTCOME outcome=hud timed_out=True elapsed_ms=\d+ wait_ms=0",
        )

    def test_deadline_race_origin_before_timeout_locks(self) -> None:
        """有效结果先于 deadline 串行完成 → ANCHOR_LOCKED；迟到 timeout 空操作。"""
        timers: list = []

        def schedule(_ms: int, cb) -> int:
            timers.append(cb)
            return 1

        def cancel(_sid: int) -> None:
            timers.clear()

        presenter, client = fake_presenter(
            w0_wait_ms=500,
            schedule_timeout=schedule,
            cancel_timeout=cancel,
        )
        presenter.set_focus_client("gtk3-im:app")
        presenter.set_caret_relative(10, 20, 2, 18)
        presenter.present(candidates=ITEMS)
        self.assertTrue(presenter.w0_active)
        presenter.apply_surface_origin("gtk3-im:app", (100, 200))
        self.assertFalse(presenter.w0_active)
        self.assertEqual(client.of(p.SetAnchor)[-1].quality, p.QUALITY_COMPOSITION)
        n = len(client.of(p.SetAnchor))
        # 计时器已被 cancel；若仍误触 timeout 也不得改写。
        presenter.expire_w0_for_test()
        self.assertEqual(len(client.of(p.SetAnchor)), n)

    def test_deadline_race_timeout_before_origin_is_h0(self) -> None:
        """deadline 先转入 H0 → 同 tick 迟到 Origin 丢弃（§5.3.0 串行化）。"""
        timers: list = []

        def schedule(_ms: int, cb) -> int:
            timers.append(cb)
            return 1

        def cancel(_sid: int) -> None:
            timers.clear()

        presenter, client = fake_presenter(
            w0_wait_ms=500,
            schedule_timeout=schedule,
            cancel_timeout=cancel,
        )
        presenter.set_focus_client("gtk3-im:app")
        presenter.set_caret_relative(10, 20, 2, 18)
        presenter.present(candidates=ITEMS)
        timers[0]()
        self.assertEqual(client.of(p.SetAnchor)[-1].quality, p.QUALITY_NONE)
        n = len(client.of(p.SetAnchor))
        presenter.apply_surface_origin("gtk3-im:app", (100, 200))
        self.assertEqual(len(client.of(p.SetAnchor)), n)

    def test_focus_change_during_w0_discards_pending(self) -> None:
        timers: list = []

        def schedule(_ms: int, cb) -> int:
            timers.append(cb)
            return 1

        def cancel(_sid: int) -> None:
            timers.clear()

        presenter, client = fake_presenter(
            w0_wait_ms=500,
            schedule_timeout=schedule,
            cancel_timeout=cancel,
        )
        presenter.set_focus_client("gtk3-im:a")
        presenter.set_caret_relative(10, 20, 2, 18)
        presenter.present(candidates=ITEMS)
        self.assertTrue(presenter.w0_active)
        presenter.set_focus_client("gtk3-im:b")
        self.assertFalse(presenter.w0_active)
        self.assertEqual(client.of(p.Show), [])
        # 旧焦点 Origin 不得复活上一个 W0。
        presenter.apply_surface_origin("gtk3-im:a", (100, 200))
        self.assertEqual(client.of(p.SetAnchor), [])


class EnvW0WaitTests(unittest.TestCase):
    def test_env_w0_wait_ms_default_and_override(self) -> None:
        from auri.panel import presenter as mod

        old = os.environ.pop("AURI_W0_WAIT_MS", None)
        try:
            self.assertEqual(mod._env_w0_wait_ms(), 80)
            os.environ["AURI_W0_WAIT_MS"] = "120"
            self.assertEqual(mod._env_w0_wait_ms(), 120)
            os.environ["AURI_W0_WAIT_MS"] = "0"
            self.assertEqual(mod._env_w0_wait_ms(), 0)
            os.environ["AURI_W0_WAIT_MS"] = "nope"
            self.assertEqual(mod._env_w0_wait_ms(), 80)
        finally:
            if old is None:
                os.environ.pop("AURI_W0_WAIT_MS", None)
            else:
                os.environ["AURI_W0_WAIT_MS"] = old


class SharedPanelTests(unittest.TestCase):
    """多个输入上下文共享一个面板：只有当前呈现方能隐藏或移动它。"""

    def test_stale_owner_cannot_hide_or_move(self) -> None:
        client = FakePanelClient()
        a = CandidatePresenter(client, lambda _i: None, lambda _d: None, w0_wait_ms=0)  # type: ignore[arg-type]
        b = CandidatePresenter(client, lambda _i: None, lambda _d: None, w0_wait_ms=0)  # type: ignore[arg-type]
        a.set_caret(10, 10, 2, 18)
        a.present(candidates=ITEMS)
        b.set_caret(500, 500, 2, 18)
        b.present(candidates=ITEMS)
        self.assertGreater(b.epoch, a.epoch)
        sent = len(client.sent)
        a.set_caret(10, 50, 2, 18)
        a.hide()
        self.assertEqual(len(client.sent), sent, "失去归属的引擎不得改动面板")
        self.assertTrue(client.visible)

    def test_regaining_ownership_starts_new_cycle(self) -> None:
        client = FakePanelClient()
        a = CandidatePresenter(client, lambda _i: None, lambda _d: None, w0_wait_ms=0)  # type: ignore[arg-type]
        b = CandidatePresenter(client, lambda _i: None, lambda _d: None, w0_wait_ms=0)  # type: ignore[arg-type]
        a.present(candidates=ITEMS)
        b.present(candidates=ITEMS)
        a.present(candidates=ITEMS, highlight=1)
        self.assertEqual(client.last_show.epoch, a.epoch)
        self.assertGreater(a.epoch, b.epoch)


class BoundaryEdgeTests(unittest.TestCase):
    def test_unchanged_boundary_is_a_hold(self) -> None:
        self.assertEqual(boundary_edge(1, (1, 2), (1, 2)), 1)
        self.assertEqual(boundary_edge(-1, (0, 3), (0, 3)), -1)
        self.assertEqual(boundary_edge(1, (0, 1), (0, 1)), 1)
        self.assertEqual(boundary_edge(-1, (0, 1), (0, 1)), -1)

    def test_a_real_page_turn_is_not_an_edge(self) -> None:
        self.assertEqual(boundary_edge(1, (0, 3), (1, 3)), 0)
        self.assertEqual(boundary_edge(1, (0, 3), (0, 3)), 0)
        self.assertEqual(boundary_edge(1, None, (0, 1)), 0)
        self.assertEqual(boundary_edge(1, (0, 0), (0, 0)), 0)

    def test_hold_refreshes_and_content_change_releases(self) -> None:
        presenter, client = fake_presenter()
        presenter.present(candidates=ITEMS, page_size=2)
        self.assertEqual(presenter.page_bounds(), (0, 2))
        n = len(client.of(p.Show))
        presenter.signal_edge(-1)
        presenter.signal_edge(-1)
        shows = client.of(p.Show)
        self.assertEqual(len(shows), n + 2)
        self.assertEqual(shows[-1].edge, -1)
        self.assertEqual(shows[-1].page, 0)
        presenter.signal_edge(0)
        self.assertEqual(client.last_show.edge, 0)
        quiet = len(client.sent)
        presenter.signal_edge(0)
        self.assertEqual(len(client.sent), quiet)
        presenter.present(candidates=ITEMS, page_size=2)
        self.assertEqual(len(client.sent), quiet, "相同内容不把已经松开的阻尼再发一帧")
        presenter.present(candidates=[CandidateItem("江")], page_size=2)
        self.assertEqual(client.last_show.edge, 0)
        presenter.hide()
        quiet = len(client.sent)
        presenter.signal_edge(1)
        self.assertEqual(len(client.sent), quiet)


class FocusEdgeTests(unittest.TestCase):
    def test_clamped_ends_hold_and_a_real_move_does_not(self) -> None:
        self.assertEqual(focus_edge(-1, (0, 2, 0, 2), (0, 2, 0, 2)), -1)
        self.assertEqual(focus_edge(1, (0, 2, 0, 2), (0, 2, 0, 2)), 0)
        self.assertEqual(focus_edge(1, (1, 2, 0, 1), (1, 2, 0, 1)), 1)
        self.assertEqual(focus_edge(-1, (1, 2, 0, 1), (1, 2, 0, 1)), 0)
        self.assertEqual(focus_edge(1, (0, 1, 0, 3), (0, 1, 1, 3)), 0)
        self.assertEqual(focus_edge(1, (0, 2, 1, 2), (1, 2, 0, 1)), 0)
        self.assertEqual(focus_edge(1, (0, 1, -1, 2), (0, 1, -1, 2)), 0)
        self.assertEqual(focus_edge(-1, None, (0, 1, 0, 1)), 0)
        self.assertEqual(focus_edge(-1, (0, 1, 0, 0), (0, 1, 0, 0)), 0)

    def test_focus_bounds_reports_the_visible_row(self) -> None:
        presenter, _client = fake_presenter()
        presenter.present(candidates=ITEMS, highlight=1, page_size=2)
        self.assertEqual(presenter.focus_bounds(), (0, 2, 1, 2))


if __name__ == "__main__":
    unittest.main()
