#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""studio_config.py — 短剧工作台本地配置与硅基流动 API 密钥管理。

管理工作区根目录下的 studio_config.json，支持安全隔离与默认模型矩阵。
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any, Dict

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

DEFAULT_CONFIG: Dict[str, Any] = {
    "api_base": "https://api.siliconflow.cn/v1",
    "api_key": "",
    # 图像模型可单独走一套密钥/端点；留空则沿用上面的文本模型配置
    "image_api_base": "",
    "image_api_key": "",
    # auto: 按端点识别（硅基流动域名走 SF，其它走 OpenAI 兼容），失败自动换另一种
    "image_api_format": "auto",
    # 生图输出参数；auto 按资产类型匹配构图比例，fixed 才使用 image_size 统一尺寸
    "image_size_mode": "auto",
    # 分辨率档位：按画幅比例换算实际宽高（4k 档长边约 3840）
    "image_resolution": "4k",
    # gpt-image-2 固定尺寸需宽高为 16 的倍数、最长边 ≤3840、总像素 ≤8.3MP
    "image_size": "3840x2160",
    "image_quality": "auto",
    # 流式预览：网关不支持时客户端自动回退为非流式
    "image_stream": True,
    "image_partial_images": 2,
    "models": {
        # Model IDs are deployment settings, never application constants.
        # An empty value makes a new install fail fast until the user chooses
        # the model supported by the configured provider.
        "text": "",
        # 剧本链路可单独指定模型；留空则沿用 text。质量优先时可填推理档
        # （如 deepseek-ai/DeepSeek-R1），服务端会自动切到 deep 推理参数。
        "script": "",
        "reasoning": "deepseek-ai/DeepSeek-R1",
        # 主模型运行中连续失败（限流打满 / 5xx / 解析崩溃 / 拒答）后按序尝试
        # 的后备模型；留空 = 不自动换模。每次尝试独立计费、独立记台账。
        "text_fallbacks": [],
        "script_fallbacks": [],
        "image": "black-forest-labs/FLUX.1-dev",
        "audio": "native-audiovisual",
        "video": "MiniMax-H3"
    },
    # 推理强度：auto = 按所选模型能力自动选档（推荐）；deep/standard 为手动覆盖。
    # 兼容旧配置：历史值 deep 仍然有效。
    "reasoning_profile": "auto",
    # 推理参数风格：auto/留空 = 自适应（已知模型族才带参数，认不出就不发）；
    # none / thinking / enable_thinking / reasoning_effort 用于强制某种风格。
    "reasoning_wire": "",
    # 写剧本单独的推理档覆盖：留空 = 跟随全局 reasoning_profile；
    # auto = 按所选模型能力自动选档（deep/standard），不按模型名猜。
    "script_reasoning_profile": "",
    # 非流式结构化调用的确定性结果缓存：启用的 stage 名单（空表 = 全关）
    # 与 TTL 小时数（0 = 关闭）。只应收修复型 / 提取型调用，创意阶段不入缓存。
    "llm_cache_stages": ["segment_completion"],
    "llm_cache_ttl_hours": 12.0,
    # 剧本/分集单批输出上限：0 = 不显式设置（交网关默认，可能触发截断）。
    # 老李预算铁律「单批 ≤8000 token」：这里取上限本身，不再用 8192 这种
    # 看着更「整」却越线的数；显式预算是治「正文缩水」的硬手段。
    "script_max_tokens": 8000,
    "comfyui": {
        "enabled": False,
        "base_url": "http://127.0.0.1:8188",
        # workflow_api.json（API 格式）原样保存；None/{} = 还没配置，出片会明确拒绝，
        # 不再用只有 KSampler 的假工作流冒充出片。
        "workflow": {},
        # 节点映射：不填则自动找 CLIPTextEncode / LoadImage。
        "prompt_node": "",
        "image_nodes": [],
        "duration_node": "",
        "ratio_node": ""
    }
}

CONFIG_FILENAME = "studio_config.json"
CONFIG_APP_DIR = "novel-to-short-drama"

# 前端设置弹窗管的键：这些键以技能根的全局配置为准，改一次所有剧目都生效。
# 项目目录里的同名配置只在「全局没写过这一项」时兜底（老项目不至于被清空 Key 后失能）。
GLOBAL_SCOPE_KEYS = (
    "api_base",
    "api_key",
    "provider",
    "reasoning_profile",
    "reasoning_wire",
    "script_reasoning_profile",
    "model",
    "models",
    "script_max_tokens",
    "llm_cache_stages",
    "llm_cache_ttl_hours",
    "image_api_base",
    "image_api_key",
    "image_api_format",
    "image_size_mode",
    "image_resolution",
    "image_size",
    "image_quality",
    "image_stream",
    "image_partial_images",
    "disable_image_model",
    "comfyui",
    "comfy_url",
    "comfy_host",
    "comfy_port",
)


def _is_unset(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (list, dict, tuple)):
        return len(value) == 0
    return False


def _apply_overlay(base: Dict[str, Any], overlay: Dict[str, Any], keys) -> Dict[str, Any]:
    """只覆盖 keys 白名单里「确实写过」的项；空串/空字典留给你低层配置兜底。"""
    for key in keys:
        if key not in overlay:
            continue
        value = overlay[key]
        if _is_unset(value):
            continue
        if isinstance(value, dict):
            merged = dict(base.get(key) or {})
            for sub_key, sub_value in value.items():
                if not _is_unset(sub_value):
                    merged[sub_key] = sub_value
            base[key] = merged
        else:
            base[key] = value
    return base


def get_skill_root() -> str:
    """技能根目录；测试可用 STUDIO_SKILL_ROOT 改到临时目录。"""
    env_root = os.environ.get("STUDIO_SKILL_ROOT", "").strip()
    if env_root and os.path.isdir(env_root):
        return os.path.abspath(env_root)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def get_global_config_path() -> str:
    # Tests and explicit deployments can pin the config root.  Normal installs
    # keep settings outside the skill directory so package updates/restarts do
    # not replace the user's configuration.
    explicit_root = os.environ.get("STUDIO_CONFIG_ROOT", "").strip()
    if explicit_root:
        return os.path.join(os.path.abspath(explicit_root), CONFIG_FILENAME)
    platform_root = (os.environ.get("APPDATA", "").strip()
                     or os.environ.get("XDG_CONFIG_HOME", "").strip())
    if not platform_root:
        platform_root = os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(platform_root, CONFIG_APP_DIR, CONFIG_FILENAME)


def get_legacy_global_config_path() -> str:
    """Location used before settings were moved to the user config directory."""
    return os.path.join(get_skill_root(), CONFIG_FILENAME)


def load_global_config() -> Dict[str, Any]:
    current = _read_config_file(get_global_config_path())
    if current:
        return current
    # Read the old location as a one-time compatibility fallback.  The next
    # save writes the same values to the stable user-level location.
    legacy = get_legacy_global_config_path()
    if os.path.abspath(legacy) != os.path.abspath(get_global_config_path()):
        current = _read_config_file(legacy)
        if current:
            try:
                _write_config(current, get_global_config_path())
            except OSError:
                pass
        return current
    return {}


def _read_config_file(cfg_path: str) -> Dict[str, Any]:
    if not os.path.isfile(cfg_path):
        return {}
    try:
        with open(cfg_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception as e:
        sys.stderr.write(f"[WARN] 读取配置失败 {cfg_path}: {e}\n")
        return {}




def load_config(project_dir: str = ".") -> Dict[str, Any]:
    """默认值 → 项目配置 → 全局配置（前端设置项以全局为准，对所有剧目生效）。"""
    cfg = dict(DEFAULT_CONFIG)
    proj_cfg = _read_config_file(os.path.join(os.path.abspath(project_dir), CONFIG_FILENAME))
    if proj_cfg:
        cfg.update(proj_cfg)
        if isinstance(proj_cfg.get("models"), dict):
            cfg["models"] = {**DEFAULT_CONFIG["models"], **proj_cfg["models"]}
        if isinstance(proj_cfg.get("comfyui"), dict):
            cfg["comfyui"] = {**DEFAULT_CONFIG["comfyui"], **proj_cfg["comfyui"]}
    cfg = _apply_overlay(cfg, load_global_config(), GLOBAL_SCOPE_KEYS)
    if isinstance(cfg.get("models"), dict):
        cfg["models"] = {**DEFAULT_CONFIG["models"], **cfg["models"]}
    if isinstance(cfg.get("comfyui"), dict):
        cfg["comfyui"] = {**DEFAULT_CONFIG["comfyui"], **cfg["comfyui"]}
    return cfg


def _ensure_gitignore(target_dir: str) -> None:
    """把配置文件名加进该目录的 .gitignore，避免密钥被提交。"""
    gitignore_path = os.path.join(target_dir, ".gitignore")
    try:
        need_add = True
        if os.path.isfile(gitignore_path):
            with open(gitignore_path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()
            if CONFIG_FILENAME in content:
                need_add = False
        if need_add:
            with open(gitignore_path, "a", encoding="utf-8", newline="\n") as f:
                f.write(f"\n# Studio Local Config (API Keys)\n{CONFIG_FILENAME}\n")
    except Exception:
        pass


def _write_config(config_data: Dict[str, Any], cfg_path: str) -> None:
    os.makedirs(os.path.dirname(cfg_path), exist_ok=True)
    tmp = cfg_path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(config_data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, cfg_path)


def _merge_incoming(current: Dict[str, Any], config_data: Dict[str, Any]) -> Dict[str, Any]:
    """深合 `comfyui`：前端只改 base_url 时不能把已保存的 workflow 覆盖掉。"""
    incoming = dict(config_data or {})
    comfy = incoming.pop("comfyui", None)
    if isinstance(comfy, dict):
        base = dict(current.get("comfyui") or {})
        current["comfyui"] = {**DEFAULT_CONFIG["comfyui"], **base, **comfy}
    return incoming


def save_config(config_data: Dict[str, Any], project_dir: str = ".") -> str:
    """持久化保存配置到项目根目录，并自动补充 .gitignore 保护敏感信息。"""
    proj_dir = os.path.abspath(project_dir)
    cfg_path = os.path.join(proj_dir, CONFIG_FILENAME)

    current = load_global_config()
    current = {**dict(DEFAULT_CONFIG), **current}
    current.update(_merge_incoming(current, config_data))
    _write_config(current, cfg_path)
    _ensure_gitignore(proj_dir)
    return cfg_path


def save_global_config(config_data: Dict[str, Any]) -> str:
    """写用户级全局配置：前端设置项在这里落一次，所有剧目共用。"""
    cfg_path = get_global_config_path()
    current = _read_config_file(cfg_path)
    current = {**dict(DEFAULT_CONFIG), **current}
    current.update(_merge_incoming(current, config_data))
    # 项目里那些非白名单键（如各项目自己的产物路径）不该混进全局配置
    scoped = {k: v for k, v in current.items() if k in GLOBAL_SCOPE_KEYS}
    _write_config(scoped, cfg_path)
    return cfg_path


def self_test() -> int:
    import tempfile
    env_before = {
        key: os.environ.get(key)
        for key in ("STUDIO_SKILL_ROOT", "STUDIO_CONFIG_ROOT")
    }
    with tempfile.TemporaryDirectory() as tmpdir:
        skill_root = os.path.join(tmpdir, "skill")
        other_project = os.path.join(tmpdir, "other-project")
        os.makedirs(skill_root, exist_ok=True)
        os.makedirs(other_project, exist_ok=True)
        os.environ["STUDIO_SKILL_ROOT"] = skill_root
        os.environ["STUDIO_CONFIG_ROOT"] = skill_root
        try:
            cfg = load_config(tmpdir)
            assert cfg["api_base"] == DEFAULT_CONFIG["api_base"], "default api_base mismatch"
            assert cfg["image_size_mode"] == "auto", "default image size mode mismatch"
            assert cfg["image_resolution"] == "4k", "default image resolution mismatch"
            assert cfg["image_size"] == "3840x2160", "default image_size mismatch"
            assert cfg["image_stream"] is True, "default image_stream mismatch"
            cfg["api_key"] = "sk-test123456"
            cfg["image_api_key"] = "sk-image7890"
            cfg["image_api_base"] = "https://image.example.com/v1"
            cfg["image_api_format"] = "openai"
            cfg["image_size_mode"] = "fixed"
            cfg["image_resolution"] = "2k"
            cfg["image_size"] = "2048x2048"
            cfg["image_quality"] = "high"
            cfg["image_stream"] = False
            cfg["image_partial_images"] = 3
            save_config(cfg, tmpdir)
            save_global_config(cfg)
            loaded = load_config(tmpdir)
            assert loaded["api_key"] == "sk-test123456", "save and load failed"
            assert loaded["image_api_key"] == "sk-image7890", "image api key lost"
            assert loaded["image_api_base"] == "https://image.example.com/v1", "image api base lost"
            assert loaded["image_api_format"] == "openai", "image api format lost"
            assert loaded["image_size_mode"] == "fixed", "image size mode lost"
            assert loaded["image_resolution"] == "2k", "image resolution lost"
            assert loaded["image_size"] == "2048x2048", "image size lost"
            assert loaded["image_quality"] == "high", "image quality lost"
            assert loaded["image_stream"] is False, "image stream lost"
            assert loaded["image_partial_images"] == 3, "image partial images lost"

            # 前端设置写全局后，另一个剧目不写任何配置也应继承同一套参数
            other = load_config(other_project)
            assert other["image_resolution"] == "2k", "global setting not shared across projects"
            assert other["image_quality"] == "high", "global quality not shared"
            assert other["image_api_base"] == "https://image.example.com/v1", "global endpoint not shared"
            assert other["image_stream"] is False, "global stream not shared"

            # 全局没写过某项时项目自己的值仍然有效；空串也不该把项目密钥擦掉
            stale = os.path.join(other_project, CONFIG_FILENAME)
            with open(stale, "w", encoding="utf-8") as f:
                json.dump({"image_quality": "low", "api_key": "sk-project-only"}, f)
            merged = load_config(other_project)
            assert merged["image_quality"] == "high", "global should win for UI-managed keys"
            assert merged["api_key"] == "sk-test123456", "global key should win when written"

            # 全局这项是空的：不能把项目自己填的 Key 擦掉
            global_path = os.path.join(skill_root, CONFIG_FILENAME)
            g_raw = json.load(open(global_path, encoding="utf-8"))
            g_raw["api_key"] = ""
            with open(global_path, "w", encoding="utf-8", newline="\n") as f:
                json.dump(g_raw, f, ensure_ascii=False, indent=2)
            merged = load_config(other_project)
            assert merged["api_key"] == "sk-project-only", "empty global key must not wipe project key"
            assert merged["image_quality"] == "high", "global should still win for other keys"
            saved_global = json.load(open(global_path, encoding="utf-8"))
            assert saved_global.get("image_resolution") == "2k", "global file missing resolution tier"

            # Old installs stored settings beside the skill. Migrate those
            # settings once, then keep using them if the skill moves.
            persistent_root = os.path.join(tmpdir, "user-config")
            os.environ["STUDIO_CONFIG_ROOT"] = persistent_root
            migrated = load_global_config()
            assert migrated.get("image_resolution") == "2k", "legacy settings were not migrated"
            assert os.path.isfile(get_global_config_path()), "persistent settings file was not created"
            save_global_config({"image_quality": "ultra"})
            assert load_config(other_project)["image_quality"] == "ultra", \
                "persistent settings did not survive a subsequent save"
            os.environ["STUDIO_SKILL_ROOT"] = os.path.join(tmpdir, "moved-skill")
            assert load_config(other_project)["image_resolution"] == "2k", \
                "settings were lost after the skill installation path changed"
        finally:
            for key, value in env_before.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
    print("✓ studio_config.py 自检通过")
    return 0


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        sys.exit(self_test())
    print(json.dumps(load_config(), ensure_ascii=False, indent=2))
