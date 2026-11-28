# -*- coding: utf-8 -*-
"""server/routers/export.py — web-safe Jianying draft export."""

from __future__ import annotations

import glob
import io
import os
import sys
import zipfile
from typing import List, Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from server.api_contract import contract_router
from pydantic import BaseModel, Field

try:
    from studio_core import export_jianying
except ImportError:
    export_jianying = None

try:
    from studio_core import export_script
except ImportError:
    export_script = None

from server.state import get_active_project_dir

router = contract_router(tags=["Export"])


class DeliveryPreflightRequest(BaseModel):
    chapter: int = Field(default=1, description="章号")
    project: Optional[str] = None
    drama: Optional[str] = None
    fresh: bool = Field(default=False, description="跳过硬缓存，按当前源重算")
    no_preflight: bool = Field(default=False, description="只跑交付门，不跑 preflight")
    write: bool = Field(default=False, description="同时写 .studio/gate_report.json")


@router.post("/api/delivery/preflight")
async def delivery_preflight(req: DeliveryPreflightRequest):
    """Web 交付页的唯一交付报告：`delivery_report.build()`。

    返回结构就是交付页「预检」卡展示的同一份 report；`write=true` 时也走
    同一个 `delivery_report.write()`，落 `.studio/gate_report.json`。
    """
    target_dir = get_active_project_dir(req.project or req.drama)
    try:
        from studio_core import delivery_report
    except ImportError as exc:
        raise HTTPException(status_code=500, detail="未找到 delivery_report 引擎") from exc

    try:
        report = delivery_report.build(
            target_dir,
            req.chapter,
            fresh=req.fresh,
            include_preflight=not req.no_preflight,
        )
        if req.write:
            delivery_report.write(target_dir, report)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"生成交付报告失败: {exc}") from exc
    return report


class ExportJianyingRequest(BaseModel):
    chapter: int = Field(default=1, description="章号")
    project: Optional[str] = None
    drama: Optional[str] = None


@router.post("/api/export/jianying")
async def export_jianying_draft(req: ExportJianyingRequest):
    """Build a Jianying draft inside the project deliver/ directory.

    Web mode never writes into the user's Jianying app folder; the browser
    downloads the generated draft package instead.
    """
    target_dir = get_active_project_dir(req.project or req.drama)
    if not export_jianying:
        raise HTTPException(status_code=500, detail="未找到 export_jianying 导出引擎")

    out_dir = os.path.join(target_dir, "deliver", f"ch-{req.chapter:03d}_jianying")
    try:
        ok, payload = export_jianying.export_jianying_project(
            project_dir=target_dir,
            chapter_num=req.chapter,
            out_dir=out_dir,
            install_to_app=False,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"导出剪映草稿失败: {exc}") from exc
    if not ok:
        raise HTTPException(status_code=400, detail=str(payload))
    return {
        "ok": True,
        "chapter": req.chapter,
        "draft_dir": os.path.relpath(payload["out_dir"], target_dir),
        "draft_name": payload.get("draft_name"),
        "fcpxml_path": os.path.relpath(payload["fcpxml_path"], target_dir),
        "srt_path": os.path.relpath(payload["srt_path"], target_dir),
        "total_shots": payload.get("total_shots"),
        "total_duration": payload.get("total_duration"),
        "message": f"第 {req.chapter} 章剪映草稿已生成，可从交付目录下载",
    }


@router.post("/api/export/jianying/download", response_class=StreamingResponse)
async def download_jianying_draft(req: ExportJianyingRequest):
    """Generate the draft and stream one zip so the browser saves it directly."""
    target_dir = get_active_project_dir(req.project or req.drama)
    if not export_jianying:
        raise HTTPException(status_code=500, detail="未找到 export_jianying 导出引擎")

    out_dir = os.path.join(target_dir, "deliver", f"ch-{req.chapter:03d}_jianying")
    try:
        ok, payload = export_jianying.export_jianying_project(
            project_dir=target_dir,
            chapter_num=req.chapter,
            out_dir=out_dir,
            install_to_app=False,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"导出剪映草稿失败: {exc}") from exc
    if not ok:
        raise HTTPException(status_code=400, detail=str(payload))

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for root, _dirs, files in os.walk(out_dir):
            for name in files:
                full = os.path.join(root, name)
                rel = os.path.relpath(full, out_dir)
                zf.write(full, rel)
    buf.seek(0)
    headers = {
        "Content-Disposition": f'attachment; filename="ch-{req.chapter:03d}_jianying.zip"',
    }
    return StreamingResponse(buf, media_type="application/zip", headers=headers)

class ExportScriptRequest(BaseModel):
    drama: Optional[str] = None
    chapter: Optional[int] = Field(default=None, description="章号：给定导出单章，缺省导出全章")


@router.post("/api/export/script", response_class=StreamingResponse)
async def export_script_format(req: ExportScriptRequest):
    """工作稿 → 行业标准剧本格式（C-BIBLE-FE@1 导出端点）。

    内部走 export_script.convert 纯格式转换：chapter 给定转换单章
    （scripts/ch-NNN.md），缺省按既有 CLI 口径 glob 全章；结果以
    text/plain; charset=utf-8 流式返回，浏览器直接下载。
    """
    target_dir = get_active_project_dir(req.drama)
    if export_script is None:
        raise HTTPException(status_code=500, detail="未找到 export_script 转换引擎")
    scripts_dir = os.path.join(target_dir, "scripts")
    files: List[str] = []
    if req.chapter is not None:
        single = os.path.join(scripts_dir, f"ch-{req.chapter:03d}.md")
        if not os.path.isfile(single):
            raise HTTPException(status_code=404, detail=f"第 {req.chapter} 章剧本不存在，无法导出")
        files = [single]
    else:
        if os.path.isdir(scripts_dir):
            files = sorted(glob.glob(os.path.join(scripts_dir, "ch-*.md")))
        if not files:
            raise HTTPException(status_code=404, detail="项目暂无剧本可导出")

    chunks = []
    for path in files:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            chunks.append(export_script.convert(f.read()))
    text = "\n".join(chunks)
    filename = (f"ch-{req.chapter:03d}_script.txt" if req.chapter is not None
                else "script_full.txt")
    headers = {"Content-Disposition": f'attachment; filename="{filename}"'}
    return StreamingResponse(
        io.BytesIO(text.encode("utf-8")),
        media_type="text/plain; charset=utf-8",
        headers=headers,
    )
