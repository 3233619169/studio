# -*- coding: utf-8 -*-
"""运行时导入图守卫：Web 启动不得把纯门禁/旧流水线模块拉进 API 进程。

静态规则在 `scripts/check_import_layers.py`；这里用独立解释器验证真实启动图，
避免 pytest 里别的测试已经把模块 import 进来导致假阴性。
"""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

_GATE_ONLY = (
    "check_h3",
    "check_delivery",
    "content_gate",
    "gate_engine",
    "ledger",
    "cast_lock",
    "stage_plan",
    "work_locks",
)


def test_api_startup_does_not_load_gate_suite():
    code = (
        "import sys\n"
        "import server.app\n"
        "bad = [n for n in %r if 'studio_core.' + n in sys.modules]\n"
        "assert not bad, bad\n"
        "assert 'studio_core.cli' not in sys.modules, 'CLI 壳进了 API 启动图'\n"
    ) % (_GATE_ONLY,)
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
