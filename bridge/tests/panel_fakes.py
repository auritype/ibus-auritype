"""测试替身：记录 presenter 发往面板的 Panel Protocol 消息。"""

from __future__ import annotations

from typing import TypeVar

from auri.panel import protocol as p
from auri.panel.presenter import CandidatePresenter

M = TypeVar("M")


def frame(msg: p.Msg, seq: int = 0) -> bytes:
    data = p.encode(msg, seq)
    assert data is not None
    return data


class FakePanelClient:
    def __init__(self) -> None:
        self.sent: list[p.Msg] = []
        self._frame_id = 0
        self._epoch = 0
        self._owner = None
        self.started = 0

    def start(self) -> bool:
        self.started += 1
        return True

    def next_frame_id(self) -> int:
        self._frame_id += 1
        return self._frame_id

    def new_epoch(self) -> int:
        self._epoch += 1
        return self._epoch

    def is_owner(self, listener) -> bool:
        return self._owner is listener

    def set_style(self, style: p.Style) -> None:
        self.sent.append(p.SetStyle(style))

    def set_anchor(self, anchor: p.SetAnchor) -> None:
        self.sent.append(anchor)

    def show(self, show: p.Show, owner) -> None:
        self._owner = owner
        self.sent.append(show)

    def hide(self, owner) -> None:
        if owner is self._owner:
            self.sent.append(p.Hide(self._epoch))

    def of(self, kind: type[M]) -> list[M]:
        return [m for m in self.sent if isinstance(m, kind)]

    @property
    def last_show(self) -> p.Show:
        shows = self.of(p.Show)
        assert shows, "候选必须呈现到面板"
        return shows[-1]

    @property
    def visible(self) -> bool:
        for m in reversed(self.sent):
            if isinstance(m, p.Show):
                return True
            if isinstance(m, p.Hide):
                return False
        return False


def fake_presenter(
    selected: list[int] | None = None,
    paged: list[int] | None = None,
    **presenter_kw,
) -> tuple[CandidatePresenter, FakePanelClient]:
    client = FakePanelClient()
    # 单测默认 W0=0：无主循环时立即 H0，行为与「立即决策」一致。
    presenter_kw.setdefault("w0_wait_ms", 0)
    presenter = CandidatePresenter(
        client,  # type: ignore[arg-type]
        on_select=(selected.append if selected is not None else lambda _i: None),
        on_page=(paged.append if paged is not None else lambda _d: None),
        **presenter_kw,
    )
    return presenter, client
