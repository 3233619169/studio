from __future__ import annotations

import importlib.util
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "check_import_layers.py"


def _load_checker():
    spec = importlib.util.spec_from_file_location("check_import_layers", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_architecture_gate_sees_function_local_reverse_imports(tmp_path):
    core = tmp_path / "studio_core"
    runners = tmp_path / "server" / "job_runners"
    core.mkdir()
    runners.mkdir(parents=True)
    (core / "bad.py").write_text(
        "def prompt():\n    from server.core.prompt_registry import prompt_registry\n",
        encoding="utf-8",
    )
    (runners / "bad.py").write_text(
        "async def run():\n    from server.routers.storyboard import find_script_text\n",
        encoding="utf-8",
    )

    problems = _load_checker().architecture_violations(tmp_path)

    assert any("studio_core/bad.py" in problem for problem in problems)
    assert any("server/job_runners/bad.py" in problem for problem in problems)


def test_architecture_gate_allows_service_direction(tmp_path):
    routers = tmp_path / "server" / "routers"
    runners = tmp_path / "server" / "job_runners"
    services = tmp_path / "server" / "services"
    routers.mkdir(parents=True)
    runners.mkdir(parents=True)
    services.mkdir(parents=True)
    (routers / "novel.py").write_text(
        "from server.services.novel_service import upload_novel\n", encoding="utf-8"
    )
    (runners / "novel.py").write_text(
        "def run():\n    from server.services.novel_service import build_plan\n", encoding="utf-8"
    )
    (services / "novel_service.py").write_text(
        "from studio_core import chapter_plan\n", encoding="utf-8"
    )

    assert _load_checker().architecture_violations(tmp_path) == []
