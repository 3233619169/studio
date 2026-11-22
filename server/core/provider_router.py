# -*- coding: utf-8 -*-
"""server/core/provider_router.py — 统一轻量多模态 API 路由层 (替代 2800 行手写 urllib 代码)。

基于异步 httpx 与标准 OpenAI/SiliconFlow 协议，提供：
1. 文本与结构化 JSON 大模型调用 (DeepSeek / Qwen / Spark / Claude 等)
2. 图像生成 (FLUX.1 / SD3.5 / DALL-E) 与图片二进制下载
3. 连接性探针与延迟测试
"""

from __future__ import annotations

import base64
import json
import logging
from typing import Any, Callable, Dict, List, Optional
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

    async def complete_text(
        self,
        prompt: str,
        system_prompt: str = "",
        model: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
        json_mode: bool = False,
    ) -> str:
        """调用文本大模型生成文本或 JSON。"""
        api_base = self.cfg.api_base.rstrip("/")
        api_key = self.cfg.api_key
        target_model = model or self.cfg.models.text or self.cfg.model

        if not api_base or "example.test" in api_base:
            raise RuntimeError(f"未配置有效的大模型 API Base URL (当前: {api_base})，请在工作室设置中配置有效服务地址")
        if not api_key:
            raise RuntimeError("未配置大模型 API Key，请在工作室设置中填入有效密钥")
        if not target_model:
            raise RuntimeError("未配置文本大模型名称，请在工作室设置中指定模型 (如 spark-x2.6, deepseek-v3 等)")

        messages: List[Dict[str, str]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})

        payload: Dict[str, Any] = {
            "model": target_model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}

        url = f"{api_base}/chat/completions"
        async with httpx.AsyncClient(timeout=180.0) as client:
            resp = await client.post(url, headers=self._headers(api_key), json=payload)
            if resp.status_code != 200:
                raise RuntimeError(f"LLM API 响应错误 ({resp.status_code}): {resp.text[:300]}")
            data = resp.json()
            choice = data["choices"][0]
            msg = choice.get("message", {})
            content = msg.get("content") or ""
            # 若深度思考模型将结果写在 reasoning_content 且 content 为空
            if not content.strip() and msg.get("reasoning_content"):
                logger.warning("LLM content 为空，回退使用 reasoning_content")
                content = msg.get("reasoning_content", "")
            return content

    async def _stream_reasoning_once(
        self,
        prompt: str,
        system_prompt: str,
        model: str,
        temperature: float,
        max_tokens: int,
    ) -> AsyncGenerator[tuple[str, str], None]:
        """单次流式请求：逐 chunk 产生 (kind, text)。供溢出护栏循环调用。"""
        api_base = self.cfg.api_base.rstrip("/")
        api_key = self.cfg.api_key

        messages: List[Dict[str, str]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})

        payload: Dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
        }
        url = f"{api_base}/chat/completions"
        async with httpx.AsyncClient(timeout=180.0) as client:
            async with client.stream("POST", url, headers=self._headers(api_key), json=payload) as response:
                if response.status_code != 200:
                    err_body = await response.aread()
                    raise RuntimeError(f"LLM 流式 API 响应错误 ({response.status_code}): {err_body.decode('utf-8', errors='ignore')[:300]}")
                async for line in response.aiter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if data_str == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data_str)
                        delta = chunk["choices"][0].get("delta", {})
                        # 思维链 chunk
                        reasoning = delta.get("reasoning_content") or delta.get("reasoning") or ""
                        if reasoning:
                            yield ("thinking", reasoning)
                        content = delta.get("content", "")
                        if content:
                            yield ("text", content)
                    except Exception:
                        pass

    async def stream_reasoning_and_text(
        self,
        prompt: str,
        system_prompt: str = "",
        model: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
        on_activity: Optional[Callable[[], None]] = None,
    ) -> AsyncGenerator[tuple[str, str], None]:
        """流式调用大模型，逐 chunk 产生 (kind, text)，其中 kind 为 'thinking' (思维链)、'text' (正文)
        或 'notice' (运行期提示，如溢出重发；调用方应透出给用户而非当正文累积)。

        空正文推理溢出护栏（事故驱动，从旧 2883 行手写层补回的缺口）：深度推理模型可能把
        token 预算全部吃在思维链上导致正文为空——流结束若「有思维链、无正文」，自动提高
        max_tokens 重发（最多再试两档，思考不重复转发），拿到正文即返回。重发不再是纯静默：
        每次重发前先产出一条 'notice'，让画布与任务卡片都能看见「为什么又没动静了」。

        ``on_activity``：每收到一个上游 chunk（含被静默吞掉的重发思考）都会调用的同步回调，
        供调用方喂任务心跳——重发轮没有任何 chunk 被转发，没有它台账会在重发期间冻结。"""
        api_base = self.cfg.api_base.rstrip("/")
        api_key = self.cfg.api_key
        target_model = model or self.cfg.models.text or self.cfg.model

        if not api_base or "example.test" in api_base:
            raise RuntimeError(f"未配置有效的大模型 API Base URL (当前: {api_base})")
        if not api_key:
            raise RuntimeError("未配置大模型 API Key")
        if not target_model:
            raise RuntimeError("未配置文本大模型名称")

        budget = max_tokens
        for attempt in range(3):
            got_text = False
            got_reasoning = False
            async for kind, text in self._stream_reasoning_once(prompt, system_prompt, target_model, temperature, budget):
                if on_activity is not None:
                    on_activity()
                if kind == "thinking":
                    got_reasoning = True
                    if attempt == 0:
                        # 只有首轮把思考转发给消费者；溢出重试的思考静默，避免画布重复推理文本
                        yield ("thinking", text)
                    continue
                got_text = True
                yield ("text", text)
            if got_text or not got_reasoning:
                return
            budget = min(budget * 2, 16384)
            logger.warning("LLM 推理溢出（有思维链无正文），第 %s 次提高 max_tokens=%s 重发", attempt + 1, budget)
            if attempt < 2:
                if on_activity is not None:
                    on_activity()
                yield ("notice", f"深度推理溢出（只有思维链没有正文），已把输出预算提高到 {budget} 重新生成")

    async def stream_text(
        self,
        prompt: str,
        system_prompt: str = "",
        model: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
    ):
        """流式调用文本大模型，逐 chunk 产生正文内容。"""
        async for kind, chunk in self.stream_reasoning_and_text(
            prompt=prompt,
            system_prompt=system_prompt,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
        ):
            if kind == "text":
                yield chunk

    async def generate_image(
        self,
        prompt: str,
        size: str = "1024x1024",
        model: Optional[str] = None,
    ) -> bytes:
        """调用生图模型（如 FLUX.1、SD3.5），返回生成的图像二进制字节。"""
        base = (self.cfg.image_api_base or self.cfg.api_base).rstrip("/")
        key = self.cfg.image_api_key or self.cfg.api_key
        target_model = model or self.cfg.models.image or "black-forest-labs/FLUX.1-dev"

        url = f"{base}/images/generations"
        payload = {
            "model": target_model,
            "prompt": prompt,
            "size": size or self.cfg.image_size,
        }

        async with httpx.AsyncClient(timeout=180.0) as client:
            resp = await client.post(url, headers=self._headers(key), json=payload)
            if resp.status_code != 200:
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
