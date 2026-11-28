# -*- coding: utf-8 -*-
"""任务台账 project 单口径 + 全局流保活的行为锁。

回归背景：全局 SSE 流的 project 过滤用 ``Job.project ==`` 精确匹配，而写入侧
用目录名、前端传绝对路径、快照 list_jobs 又是四路 LIKE——三种口径并存导致
新任务的实时 task_update 帧全部丢失（只剩 30s 轮询兜底）。

根治后不变量：
- 列值域 canonical：``jobs.project`` 恒为目录名（写入归一 + init_db 自愈遗留行）；
- 读侧单口径：list_jobs / list_global_task_events 都走 project_key 精确匹配，
  模糊 LIKE 连同名子串剧目一起误伤（"demo" 命中 "demo2"），一并消灭；
- 全局观察流空闲时补 event:heartbeat（observer 传输保活，与 per-job 的
  running-gated 业务心跳语义刻意不同）。
"""

import os
import threading

import pytest
from fastapi.testclient import TestClient

from server.app import create_app
from server.core import db
from server.routers import tasks as tasks_router


@pytest.fixture()
def ledger_db(tmp_path, monkeypatch):
    """独占 SQLite 台账，并把默认路径重定向过去（app 与 db 助手同源）。"""
    path = str(tmp_path / "scope.db")
    monkeypatch.setattr("server.core.db.get_default_db_path", lambda: path)
    return path


def _rearm_init_heal(path: str) -> None:
    """清掉 init_db 的进程内 memo，让下一次调用重新执行自愈。"""
    db._INITIALISED.discard(os.path.abspath(path))


def test_init_db_heals_legacy_path_shaped_projects(ledger_db):
    """init_db 把绝对路径形遗留行归一为目录名，且幂等、不动其他字段。"""
    db.init_db(ledger_db)
    legacy = db.create_job("script_generation", project=r"C:\ws\projects\demo", db_path=ledger_db)
    posix = db.create_job("asset_extract", project="/mnt/projects/posix-drama", db_path=ledger_db)
    plain = db.create_job("video", project="plain-name", db_path=ledger_db)

    _rearm_init_heal(ledger_db)
    db.init_db(ledger_db)

    assert db.get_job(legacy["id"], db_path=ledger_db)["project"] == "demo"
    assert db.get_job(posix["id"], db_path=ledger_db)["project"] == "posix-drama"
    assert db.get_job(plain["id"], db_path=ledger_db)["project"] == "plain-name"

    # 幂等：再跑一遍不报错、不再变化。
    _rearm_init_heal(ledger_db)
    db.init_db(ledger_db)
    assert db.get_job(legacy["id"], db_path=ledger_db)["project"] == "demo"


def test_writes_are_canonicalised_at_storage_layer(ledger_db):
    """写入侧归一：绕过 job_submit 直接 create_job 也只会得到目录名。"""
    job = db.create_job("script_generation", project=r"C:\ws\projects\demo", db_path=ledger_db)
    assert job["project"] == "demo"


def test_list_jobs_exact_scope_no_substring_bleed(ledger_db):
    """精确单口径回归：'demo' 不得 LIKE 误伤 'demo2'（旧四路 LIKE 的缺陷）。"""
    demo = db.create_job("script_generation", project="demo", db_path=ledger_db)
    db.create_job("script_generation", project="demo2", db_path=ledger_db)

    items, total = db.list_jobs(project="demo", db_path=ledger_db)
    assert total == 1 and items[0]["id"] == demo["id"]

    # 传绝对路径同样精确命中目录名行（前端传的就是绝对路径）。
    items, total = db.list_jobs(project=r"C:\anywhere\projects\demo", db_path=ledger_db)
    assert total == 1 and items[0]["id"] == demo["id"]


def test_global_events_filter_matches_snapshot_scope(ledger_db):
    """全局事件流与快照同口径：目录名行对绝对路径过滤可见（回归主场景）。"""
    job = db.create_job("script_generation", project="demo", db_path=ledger_db)
    db.add_job_event(job["id"], "status", data={"status": "running"}, db_path=ledger_db)

    events = db.list_global_task_events(0, project=r"C:\anywhere\projects\demo", db_path=ledger_db)
    # 入队初始 status 事件 + 手写 running 事件，全部属于该 job 且都能按绝对路径过滤到。
    assert len(events) == 2
    assert all(e["job_id"] == job["id"] for e in events)
    assert db.list_global_task_events(0, project="demo", db_path=ledger_db) != []
    assert db.list_global_task_events(0, project="demo2", db_path=ledger_db) == []


def test_global_stream_emits_heartbeat_when_idle(ledger_db, monkeypatch):
    """观察流空闲保活：无事件 ≥阈值时下发 event:heartbeat，id=当前游标。

    这帧喂前端 75s 看门狗——没有它，全局流在静默期会被空闲看门狗反复掐断，
    累计 24 次失败后彻底死亡（页面安静半小时后只剩 30s 轮询）。
    """
    monkeypatch.setattr(tasks_router, "GLOBAL_STREAM_HEARTBEAT_SECONDS", 0.05)
    lines: list[str] = []
    got_heartbeat = threading.Event()

    def consume(client: TestClient) -> None:
        with client.stream("GET", "/api/tasks/events") as response:
            for line in response.iter_lines():
                lines.append(line)
                if "heartbeat" in line:
                    got_heartbeat.set()
                    break

    with TestClient(create_app()) as client:
        reader = threading.Thread(target=consume, args=(client,), daemon=True)
        reader.start()
        assert got_heartbeat.wait(timeout=10), f"10s 内未见 heartbeat 帧，实际收到: {lines[:20]}"
        reader.join(timeout=5)

    assert any("snapshot" in line for line in lines)


def test_global_stream_heartbeat_margin():
    """保活间隔必须明显短于前端 75s 空闲看门狗（≥3 倍裕量才算保活）。"""
    assert 0 < tasks_router.GLOBAL_STREAM_HEARTBEAT_SECONDS < 75.0 / 3
