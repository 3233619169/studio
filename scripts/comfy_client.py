#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""comfy_client.py — ComfyUI 云端/本地多环境调度器与 Minimax H3 工作流对接。

支持：
1. 灵活适配云端实例 URL（如 AutoDL、公网 IP、自定义域名、端口映射）与本地实例 (:8188)
2. 探测 ComfyUI 连通性、系统显卡型号 (GPU) 与显存使用率
3. 向 /prompt 提交 Minimax H3 图生视频 / 多镜头连贯工作流
4. 任务状态与历史产物轮询
5. 独立自测契约
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Any, Dict, List, Optional, Tuple

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")


class ComfyClient:
    def __init__(self, host_or_url: str = "127.0.0.1", port: Optional[int] = 8188):
        raw = str(host_or_url or "").strip()
        if not raw:
            raw = "127.0.0.1"

        if raw.startswith("http://") or raw.startswith("https://"):
            # 完整 URL 格式
            parsed = urllib.parse.urlparse(raw)
            scheme = parsed.scheme or "http"
            netloc = parsed.netloc
            path = parsed.path.rstrip("/")
            self.base_url = f"{scheme}://{netloc}{path}".rstrip("/")
            self.host = parsed.hostname or "127.0.0.1"
            self.port = parsed.port or (443 if scheme == "https" else 80)
        else:
            # host[:port] 格式
            if ":" in raw:
                parts = raw.split(":", 1)
                self.host = parts[0]
                try:
                    self.port = int(parts[1])
                except Exception:
                    self.port = port or 8188
            else:
                self.host = raw
                self.port = port if (port is not None and port > 0) else 8188
            self.base_url = f"http://{self.host}:{self.port}"

    def check_connection(self, timeout: float = 3.0) -> Dict[str, Any]:
        """探测 ComfyUI (云端或本地) 是否在线及系统硬件信息。"""
        url = f"{self.base_url}/system_stats"
        try:
            req = urllib.request.Request(
                url,
                headers={"User-Agent": "NovelShortDrama-Studio/3.9", "Accept": "application/json"}
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                if resp.status == 200:
                    data = json.loads(resp.read().decode("utf-8"))
                    devices: List[str] = []
                    try:
                        dev_list = data.get("devices", [])
                        for d in dev_list:
                            name = d.get("name", "GPU")
                            total_vram = d.get("vram_total", 0)
                            free_vram = d.get("vram_free", 0)
                            if total_vram > 0:
                                gb_total = round(total_vram / (1024 ** 3), 1)
                                gb_free = round(free_vram / (1024 ** 3), 1)
                                devices.append(f"{name} ({gb_free}G/{gb_total}G)")
                            else:
                                devices.append(name)
                    except Exception:
                        pass

                    gpu_desc = devices[0] if devices else "云端 GPU 在线"
                    return {
                        "online": True,
                        "stats": data,
                        "base_url": self.base_url,
                        "host": self.host,
                        "port": self.port,
                        "devices": devices,
                        "gpu_name": gpu_desc
                    }
        except Exception as e:
            return {
                "online": False,
                "error": str(e),
                "base_url": self.base_url,
                "host": self.host,
                "port": self.port
            }
        return {"online": False, "base_url": self.base_url}

    def queue_prompt(self, workflow_prompt: Dict[str, Any], client_id: str = "studio-client") -> Dict[str, Any]:
        """向 ComfyUI 提交工作流任务（本地 `/prompt`，云端反代兼容 `/api/prompt`）。"""
        payload = {"prompt": workflow_prompt, "client_id": client_id}
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        last_error = ""
        for path in ("/prompt", "/api/prompt"):
            req = urllib.request.Request(
                f"{self.base_url}{path}",
                data=data,
                headers={
                    "Content-Type": "application/json",
                    "User-Agent": "NovelShortDrama-Studio/3.9"
                }
            )
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as he:
                err_body = he.read().decode("utf-8", errors="replace")
                last_error = f"HTTP {he.code}: {err_body or he.reason}"
                if he.code not in (404, 405):
                    return {"error": last_error}
            except Exception as e:
                last_error = str(e)
        return {"error": last_error or "ComfyUI 提交失败"}

    def get_history(self, prompt_id: str) -> Dict[str, Any]:
        """获取任务历史产物（本地 `/history`，云端兼容 `/api/history`）。"""
        for path in (f"/history/{prompt_id}", f"/api/history/{prompt_id}"):
            try:
                with urllib.request.urlopen(f"{self.base_url}{path}", timeout=10) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as he:
                if he.code == 404:
                    continue
                return {"error": f"HTTP {he.code}: {he.reason}"}
            except Exception as e:
                return {"error": str(e)}
        return {"error": "ComfyUI 历史接口不可用"}

    def get_queue(self) -> Dict[str, Any]:
        """获取当前排队与执行中的任务（用于进度轮询）。"""
        for path in ("/queue", "/api/queue"):
            try:
                with urllib.request.urlopen(f"{self.base_url}{path}", timeout=5) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as he:
                if he.code == 404:
                    continue
                return {"error": f"HTTP {he.code}: {he.reason}"}
            except Exception as e:
                return {"error": str(e)}
        return {"error": "ComfyUI 队列接口不可用"}

    def upload_image(self, image_bytes: bytes, filename: str) -> Dict[str, Any]:
        """上传参考图到 ComfyUI 输入目录，返回 {name, subfolder, type}。

        ComfyUI 官方路由是 `/upload/image`，部分反代/旧版只暴露 `/api/upload/image`；
        两个都试，拿到 `name` 才算成功。失败返回 `{"error": ...}`，绝不返回假文件名。
        """
        if not image_bytes:
            return {"error": "参考图内容为空"}
        boundary = "----NovelShortDrama" + uuid.uuid4().hex
        safe_name = re.sub(r"[^0-9A-Za-z._-]+", "_", os.path.basename(filename)) or "ref.png"
        parts = [
            ("--" + boundary).encode("utf-8"),
            b'Content-Disposition: form-data; name="image"; filename="' + safe_name.encode("utf-8") + b'"',
            b"Content-Type: application/octet-stream",
            b"",
            image_bytes,
            ("--" + boundary).encode("utf-8"),
            b'Content-Disposition: form-data; name="type"',
            b"",
            b"input",
            ("--" + boundary + "--").encode("utf-8"),
            b"",
        ]
        body = b"\r\n".join(parts)
        for path in ("/upload/image", "/api/upload/image"):
            req = urllib.request.Request(
                f"{self.base_url}{path}", data=body,
                headers={"Content-Type": "multipart/form-data; boundary=" + boundary,
                         "User-Agent": "NovelShortDrama-Studio/3.9"})
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    if isinstance(data, dict) and data.get("name"):
                        return data
            except Exception as e:
                last = str(e)
                continue
        return {"error": last if "last" in locals() else "upload failed"}

    def view_file(self, filename: str, subfolder: str = "", type_: str = "output") -> bytes:
        """下载 ComfyUI 输出文件（/view 或 /api/view）。"""
        query = urllib.parse.urlencode({"filename": filename, "subfolder": subfolder, "type": type_ or "output"})
        for path in ("/view", "/api/view"):
            try:
                with urllib.request.urlopen(f"{self.base_url}{path}?{query}", timeout=120) as resp:
                    blob = resp.read()
                    if blob:
                        return blob
            except Exception:
                continue
        raise ValueError("ComfyUI 输出下载失败：%s" % filename)

    @staticmethod
    def first_video_output(entry: Dict[str, Any]) -> Optional[Dict[str, str]]:
        """从 /history 的 outputs 里挑第一个视频文件。

        兼容 `VHS_VideoCombine` 的 `gifs`、核心 `SaveVideo`/自定义节点的 `videos`，
        以及部分节点把 mp4 放在 `images` 里的写法；只认视频后缀，绝不把帧序列
        当视频落盘。
        """
        outputs = (entry or {}).get("outputs") or {}
        if not isinstance(outputs, dict):
            return None
        video_ext = (".mp4", ".webm", ".mov", ".mkv", ".gif")
        for node in outputs.values():
            if not isinstance(node, dict):
                continue
            for key in ("videos", "gifs", "images", "video"):
                items = node.get(key)
                if isinstance(items, dict):
                    items = [items]
                if not isinstance(items, list):
                    continue
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    name = str(item.get("filename") or "").strip()
                    if name and name.lower().endswith(video_ext):
                        return {"filename": name,
                                "subfolder": str(item.get("subfolder") or ""),
                                "type": str(item.get("type") or "output")}
        return None

    def download_video_output(self, prompt_id: str) -> Tuple[bytes, str]:
        """取任务历史里的第一个视频并下载；返回 (字节, 文件名)。"""
        hist = self.get_history(prompt_id)
        entry = hist.get(prompt_id) if isinstance(hist, dict) else None
        if not isinstance(entry, dict):
            raise ValueError("ComfyUI 历史里找不到任务 %s" % prompt_id)
        picked = self.first_video_output(entry)
        if not picked:
            raise ValueError("ComfyUI 任务完成但 outputs 里没有视频文件（检查 SaveVideo/VHS 节点）")
        blob = self.view_file(picked["filename"], picked["subfolder"], picked["type"])
        return blob, picked["filename"]


def self_test() -> int:
    """自测契约：验证类构造、云端 URL 解析与离线探测容错。"""
    c1 = ComfyClient("http://region-42.autodl.pro:38291")
    assert c1.base_url == "http://region-42.autodl.pro:38291", f"URL 解析异常: {c1.base_url}"
    assert c1.port == 38291, f"端口解析异常: {c1.port}"

    c2 = ComfyClient("192.168.1.100", 8189)
    assert c2.base_url == "http://192.168.1.100:8189", f"Host/Port 异常: {c2.base_url}"

    c3 = ComfyClient("127.0.0.1")
    res = c3.check_connection(timeout=0.1)
    assert "online" in res, "缺少 online 键"
    assert "base_url" in res, "缺少 base_url 键"
    print("✓ ComfyClient 基础契约与云端 URL 解析全部通过")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="ComfyUI 云端/本地调度工具")
    parser.add_argument("--self-test", action="store_true", help="运行独立自测契约")
    parser.add_argument("--url", default="", help="ComfyUI 完整 URL")
    parser.add_argument("--host", default="127.0.0.1", help="ComfyUI 主机地址")
    parser.add_argument("--port", type=int, default=8188, help="ComfyUI 端口")
    parser.add_argument("--check", action="store_true", help="探测连接状态")
    args = parser.parse_args(argv)

    if args.self_test:
        return self_test()

    client = ComfyClient(args.url or args.host, args.port)
    if args.check:
        res = client.check_connection()
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("online") else 1

    print("ComfyClient ready. 使用 --check 探测连接。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
