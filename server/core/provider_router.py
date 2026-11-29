# -*- coding: utf-8 -*-
"""server/core/provider_router.py — 生图 + 设置页连接探针 + 配置读取入口。

基于异步 httpx 与标准 OpenAI/SiliconFlow 协议，提供：
1. 图像生成 (FLUX.1 / SD3.5 / DALL-E) 与图片二进制下载
2. 设置页连接探针与延迟测试
3. 配置读取入口 (.cfg)

文本 LLM 通道已由 server/core/structured_llm.py PydanticAI 通道唯一承接。
"""

from __future__ import annotations

import base64
import logging
from typing import Any, Dict, Optional, Sequence
import httpx

from server.config import StudioConfig, load_config
from server.state import get_active_project_dir, get_workspace_root

logger = logging.getLogger("provider_router")


def _is_valid_config(c: Optional[StudioConfig]) -> bool:
    if not c:
        return False
    base = (c.api_base or "").strip().lower()
    key = (c.api_key or "").strip()
    return bool(base and "example.test" not in base and key)


class ProviderRouter:
    def __init__(self, cfg: Optional[StudioConfig] = None, project_dir: Optional[str] = None):
        if cfg:
            self.cfg = cfg
            return

        # 优先读取指定项目或活跃项目目录下的配置
        active_dir = project_dir or get_active_project_dir()
        p_cfg = load_config(active_dir) if active_dir else None
        root_cfg = load_config(get_workspace_root())

        if _is_valid_config(p_cfg):
            self.cfg = p_cfg
        elif _is_valid_config(root_cfg):
            self.cfg = root_cfg
        elif p_cfg and (p_cfg.api_key or p_cfg.models.text or p_cfg.model):
            self.cfg = p_cfg
        else:
            self.cfg = root_cfg or StudioConfig()

    def _headers(self, api_key: str) -> Dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        return headers

    async def generate_image(
        self,
        prompt: str,
        size: str = "1024x1024",
        model: Optional[str] = None,
        reference_images: Optional[Sequence[str]] = None,
    ) -> bytes:
        """调用生图模型（如 FLUX.1、SD3.5），返回生成的图像二进制字节。"""
        if not str(prompt or "").strip():
            raise ValueError("生图提示词为空")
        base = (self.cfg.image_api_base or self.cfg.api_base).rstrip("/")
        key = self.cfg.image_api_key or self.cfg.api_key
        target_model = model or self.cfg.models.image or "black-forest-labs/FLUX.1-dev"
        target_size = size or self.cfg.image_size
        refs = [str(r).strip() for r in (reference_images or ()) if str(r).strip()]

        if refs:
            url = f"{base}/images/edits"
            payload: Dict[str, Any] = {
                "model": target_model,
                "prompt": prompt,
                "images": [{"image_url": uri} for uri in refs],
                "size": target_size,
            }
        else:
            url = f"{base}/images/generations"
            payload = {
                "model": target_model,
                "prompt": prompt,
                "size": target_size,
            }

        quality = str(getattr(self.cfg, "image_quality", "") or "").strip().lower()
        if quality in {"low", "medium", "high"}:
            payload["quality"] = quality
        if refs and "gpt-image-" in target_model.lower():
            payload["input_fidelity"] = "high"

        async with httpx.AsyncClient(timeout=180.0) as client:
            resp = await client.post(url, headers=self._headers(key), json=payload)
            if resp.status_code != 200:
                if refs:
                    raise RuntimeError(
                        f"参考图生图失败 ({url}, HTTP {resp.status_code}): {resp.text[:300]}；"
                        "已禁止自动回退无参考文生图，请核对图像配置对 /images/edits "
                        "(images[].image_url) 的支持情况，或下载母图与视角提示词在外部手动图生图后上传至该视角槽位。"
                    )
                raise RuntimeError(f"生图 API 错误 ({resp.status_code}): {resp.text[:300]}")
            data = resp.json()
            items = data.get("data") or []
            if not items:
                raise RuntimeError("生图 API 未返回图像数据")

            first = items[0]
            if "b64_json" in first:
                return base64.b64decode(first["b64_json"])
            if "url" in first:
                img_url = first["url"]
                img_resp = await client.get(img_url, timeout=60.0)
                if img_resp.status_code == 200:
                    return img_resp.content
                raise RuntimeError(f"下载生成的图片失败: HTTP {img_resp.status_code}")

            raise RuntimeError("生图响应中未找到 url 或 b64_json 字段")

    async def test_llm(
        self,
        provider: str = "custom",
        api_key: Optional[str] = None,
        api_base: Optional[str] = None,
        model: Optional[str] = None,
    ) -> Dict[str, Any]:
        """连接性探针：发送极短请求测试模型可用性与延迟。"""
        target_base = (api_base or self.cfg.api_base).rstrip("/")
        target_key = api_key if api_key is not None else self.cfg.api_key
        target_model = model or self.cfg.models.text or self.cfg.model

        url = f"{target_base}/chat/completions"
        payload = {
            "model": target_model,
            "messages": [{"role": "user", "content": "Hello"}],
            "max_tokens": 5,
        }

        import time
        t0 = time.time()
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(url, headers=self._headers(target_key), json=payload)
                elapsed_ms = int((time.time() - t0) * 1000)
                if resp.status_code == 200:
                    return {"ok": True, "latency_ms": elapsed_ms, "model": target_model}
                return {
                    "ok": False,
                    "status_code": resp.status_code,
                    "error": f"HTTP {resp.status_code}: {resp.text[:200]}",
                }
        except Exception as e:
            return {"ok": False, "error": str(e)}
