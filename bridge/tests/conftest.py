"""单元测试不得拉起真实候选面板；E2E 测试显式传入可执行文件路径。"""

import os

os.environ.setdefault("AURITYPE_PANEL", "none")
