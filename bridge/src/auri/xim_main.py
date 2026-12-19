"""``auritype-xim`` 入口。由 systemd 用户单元拉起，不进 IBus 引擎进程。"""

from __future__ import annotations

import logging
import time

from auri.xim_bridge import supervise


def main() -> int:
    logging.basicConfig(
        level=logging.INFO, format="auritype-xim: %(levelname)s: %(message)s"
    )
    return supervise(sleep=time.sleep)


if __name__ == "__main__":
    raise SystemExit(main())
