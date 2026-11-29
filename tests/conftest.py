"""Pytest configuration and global hooks.

This file provides workspace hygiene protection:
Any tests calling tempfile.mkdtemp(..., dir=ROOT) or tempfile.TemporaryDirectory(..., dir=ROOT)
are automatically redirected into `.tmp/test_scratch` so that test failures, interrupted runs,
or Windows file lock delays never litter the project root directory.
"""

import os
import shutil
import sys
import tempfile
import pytest

_REPO_ROOT = os.path.normcase(os.path.realpath(os.path.abspath(os.path.dirname(os.path.dirname(__file__)))))
_TEST_TMP_DIR = os.path.join(_REPO_ROOT, ".tmp", "test_scratch")

# Patch tempfile to redirect dir=ROOT into .tmp/test_scratch
_orig_mkdtemp = tempfile.mkdtemp
_orig_tempdir = tempfile.TemporaryDirectory


def _is_repo_root(path):
    if not path:
        return False
    try:
        return os.path.normcase(os.path.realpath(os.path.abspath(path))) == _REPO_ROOT
    except Exception:
        return False


def _safe_mkdtemp(*args, **kwargs):
    target = kwargs.get("dir")
    if target is None:
        target = tempfile.gettempdir()
    if _is_repo_root(target):
        os.makedirs(_TEST_TMP_DIR, exist_ok=True)
        kwargs["dir"] = _TEST_TMP_DIR
    return _orig_mkdtemp(*args, **kwargs)


class _SafeTemporaryDirectory(_orig_tempdir):
    def __init__(self, suffix=None, prefix=None, dir=None, **kwargs):
        target = dir if dir is not None else tempfile.gettempdir()
        if _is_repo_root(target):
            os.makedirs(_TEST_TMP_DIR, exist_ok=True)
            dir = _TEST_TMP_DIR
        # Python 3.8 TemporaryDirectory doesn't have ignore_cleanup_errors
        try:
            super().__init__(suffix=suffix, prefix=prefix, dir=dir, **kwargs)
        except TypeError:
            super().__init__(suffix=suffix, prefix=prefix, dir=dir)


tempfile.mkdtemp = _safe_mkdtemp
tempfile.TemporaryDirectory = _SafeTemporaryDirectory


def _cleanup_test_scratch():
    if os.path.exists(_TEST_TMP_DIR):
        shutil.rmtree(_TEST_TMP_DIR, ignore_errors=True)
    try:
        scripts_dir = os.path.join(_REPO_ROOT, "scripts")
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        import clean_workspace
        dirs, files = clean_workspace.find_debris(_REPO_ROOT)
        for d in dirs:
            shutil.rmtree(d, ignore_errors=True)
        for f in files:
            try:
                os.remove(f)
            except OSError:
                pass
    except Exception:
        pass


@pytest.hookimpl(tryfirst=True)
def pytest_sessionstart(session):
    os.makedirs(_TEST_TMP_DIR, exist_ok=True)


@pytest.fixture(autouse=True)

def _isolate_workspace_state(monkeypatch, tmp_path):
    """`.studio_workspace_state.json` 也是跨进程落盘的全局状态：测试只要调到
    set_active_project_dir（直调或经 switch_drama）就会把「当前剧目」写进真实
    工作区——2026-11-21 跑契约套件后 active_project 曾被写成
    tests/fixtures/golden，Studio 下次启动就把测试夹具当成了当前剧目。
    每个测试各自指向独立工作区根；测试自带 STUDIO_WORKSPACE_ROOT 覆盖时
    以测试内的设置为准，互不冲突。
    """
    monkeypatch.setenv("STUDIO_WORKSPACE_ROOT", str(tmp_path / "ws_root"))
    monkeypatch.setenv("STUDIO_ALLOW_EXTERNAL_PROJECTS", "1")
    # TestClient 会跑 lifespan，lifespan 会「保证监督器进程存在」；测试里
    # 绝不能为了一条健康检查用例把真实 supervisor / worker 拉起来。
    monkeypatch.setenv("STUDIO_DISABLE_WORKER_SUPERVISION", "1")
    yield


@pytest.fixture
def minimal_project(tmp_path):
    """§14.1 最小测试项目 fixture（只写最小文件，不读真实项目）。"""
    import json

    proj = tmp_path / "proj"
    (proj / "storyboard").mkdir(parents=True)
    (proj / "assets").mkdir(parents=True)

    (proj / "drama_meta.json").write_text(
        json.dumps(
            {
                "asset_material_mode": "M1",
                "video_model": "seedance25",
                "aspect_ratio": "16:9",
            },
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    (proj / "03-画风锁.md").write_text("STYLE: anime cel, 16:9\n", encoding="utf-8")
    (proj / "storyboard" / "ch-001.json").write_text(
        json.dumps(
            {
                "segments": [
                    {
                        "segment_id": 1,
                        "subjects": [
                            {
                                "slot": 1,
                                "entity_id": "ENT-CHR-001",
                                "look_uid": "LK-000001",
                                "name": "叶飞",
                            }
                        ],
                        "shots": [
                            {
                                "no": 1,
                                "size": "中景",
                                "action_cn": "叶飞转身",
                                "cast_overrides": [],
                            }
                        ],
                    }
                ]
            },
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    (proj / "assets" / ".asset_list.json").write_text(
        json.dumps(
            {
                "version": 2,
                "schema_version": 2,
                "revision": 1,
                "next_look_seq": 2,
                "identities": {
                    "ENT-CHR-001": {
                        "entity_id": "ENT-CHR-001",
                        "base_code": "CHR-001",
                        "kind": "character",
                        "canonical_name": "叶飞",
                        "names": [],
                        "cast_ref": None,
                        "marks": [],
                        "distinct_from": [],
                    }
                },
                "looks": {
                    "LK-000001": {
                        "uid": "LK-000001",
                        "entity_id": "ENT-CHR-001",
                        "look_id": "CHR-001",
                        "variant_type": "base",
                        "label": "默认",
                        "from": {"chapter": 1},
                        "parent_uid": None,
                        "face_ref_uid": None,
                        "marks_added": [],
                        "concealed_marks": [],
                        "conceal": False,
                        "status": "active",
                    }
                },
                "proposals": [],
                "merge_media_pending": [],
            },
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    (proj / "assets" / "ref_manifest.json").write_text(
        json.dumps(
            {"schema_version": 2, "media_revision": 1, "looks": {}, "orphans": []},
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    return proj


@pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session, exitstatus):
    _cleanup_test_scratch()
