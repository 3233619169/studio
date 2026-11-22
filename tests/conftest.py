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
def _isolate_llm_cache(monkeypatch, tmp_path):
    """LLM 结果缓存是**跨进程落盘**的全局状态：精修/分镜的 handler 侧缓存会把
    上一次运行生成的条目写进真实缓存目录，下一次运行同输入直接回放，模型
    调用桩不再被触发——断言就漂了。每个测试各自指向独立目录并前后清空，
    与 task_tracker.reset() 同一套隔离纪律。测试自带的同名 fixture（如
    test_llm_cache）后实例化，会覆盖这里的 env，互不冲突。
    """
    scripts_dir = os.path.join(_REPO_ROOT, "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import llm_cache
    monkeypatch.setenv(llm_cache.CACHE_DIR_ENV, str(tmp_path / "llm_cache"))
    llm_cache.clear_cache()
    yield
    llm_cache.clear_cache()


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
    yield


@pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session, exitstatus):
    _cleanup_test_scratch()
