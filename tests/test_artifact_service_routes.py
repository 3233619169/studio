"""HTTP-level regressions for service-backed novel routes."""

from __future__ import annotations

from fastapi.testclient import TestClient

from server.app import create_app
from server.services import novel_service


def test_parse_failure_is_http_500_and_does_not_write_manifest(tmp_path, monkeypatch):
    project = tmp_path / "drama"
    project.mkdir()
    (project / "00-原著全文.txt").write_text("第1章 原文\n正文", encoding="utf-8")
    manifest = project / ".studio" / "chapter-split.json"

    def broken_parser(_text):
        raise RuntimeError("parser exploded")

    monkeypatch.setattr(novel_service.novel_index, "detect_chapters", broken_parser)
    client = TestClient(create_app())
    response = client.post("/api/novel/parse-chapters", json={"project": str(project)})
    assert response.status_code == 500
    assert "parser exploded" in response.json()["detail"]
    assert not manifest.exists()
    assert not (project / "chapters").exists()
    assert not (project / "00-原著章节.md").exists()


def test_upload_existing_source_returns_409_without_overwrite(tmp_path):
    project = tmp_path / "drama"
    project.mkdir()
    source = project / "00-原著全文.txt"
    source.write_text("canonical", encoding="utf-8")
    client = TestClient(create_app())
    response = client.post("/api/novel/upload", data={"project": str(project), "text": "replacement"})
    assert response.status_code == 409
    assert source.read_text(encoding="utf-8") == "canonical"
