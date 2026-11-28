"""HTTP contract for the Jianying ZIP download endpoint (no delivery gate)."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from server.app import create_app


def _client():
    return TestClient(create_app())


def test_jianying_download_streams_zip(monkeypatch, tmp_path):
    project = tmp_path / "projects" / "demo"
    project.mkdir(parents=True)
    out_dir = project / "deliver" / "ch-001_jianying"

    def fake_export(*, project_dir, chapter_num, out_dir, install_to_app):
        out_path = Path(out_dir)
        out_path.mkdir(parents=True, exist_ok=True)
        (out_path / "draft_content.json").write_text("{}", encoding="utf-8")
        (out_path / "manifest.json").write_text(
            '{"schema_version": 1, "artifacts": []}', encoding="utf-8")
        return True, {
            "out_dir": str(out_path),
            "draft_name": "ch-001",
            "fcpxml_path": str(out_path / "draft.fcpxml"),
            "srt_path": str(out_path / "ch-001.srt"),
            "total_shots": 1,
            "total_duration": 3.0,
        }

    monkeypatch.setattr(
        "server.routers.export.export_jianying",
        SimpleNamespace(export_jianying_project=fake_export),
    )
    response = _client().post(
        "/api/export/jianying/download",
        json={"project": str(project), "chapter": 1},
    )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/zip"
    assert "ch-001_jianying.zip" in response.headers["content-disposition"]
    # 门禁已移除：不再有任何 X-Delivery-* 响应头。
    assert not any(
        key.lower().startswith("x-delivery-") for key in response.headers
    )
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        names = archive.namelist()
        assert "draft_content.json" in names
        assert "manifest.json" in names
