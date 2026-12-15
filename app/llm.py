"""LLM calls for tmm-web: search suggestions, agent search and the AI-scrape fallback.

Every call resolves its endpoint through llm_provider.resolve_active()
(docgraphical-style app-wide provider management: persisted current ->
env fallback -> first file provider). The legacy flat settings fields
(cfg=dict with llm_base_url/llm_model/llm_key/...) are still accepted as an
explicit cfg override for tests and the settings-page connectivity probe.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

import httpx

from . import config, llm_provider


class LlmError(Exception):
    pass


# Preset catalog for the settings dialog (templates only -- saving one turns
# it into a file provider in llm.json). Behavior (urlMode/keyMode/category)
# follows docgraphical's provTypes().
PROVIDERS = [
    {"id": "openai", "name": "OpenAI", "category": "Cloud", "base_url": "https://api.openai.com/v1", "model": "gpt-5-mini", "urlMode": "fixed", "keyMode": "require"},
    {"id": "anthropic", "name": "Anthropic (Claude)", "category": "Cloud", "base_url": "https://api.anthropic.com/v1", "model": "claude-haiku-4-5", "urlMode": "fixed", "keyMode": "require"},
    {"id": "google", "name": "Google (Gemini)", "category": "Cloud", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai", "model": "gemini-2.5-flash", "urlMode": "fixed", "keyMode": "require"},
    {"id": "meta", "name": "Meta (Muse)", "category": "Cloud", "base_url": "https://api.meta.ai/v1", "model": "muse-ember-1.0", "urlMode": "fixed", "keyMode": "require"},
    {"id": "xai", "name": "xAI (Grok)", "category": "Cloud", "base_url": "https://api.x.ai/v1", "model": "grok-4-fast", "urlMode": "fixed", "keyMode": "require"},
    {"id": "deepseek", "name": "DeepSeek", "category": "Cloud", "base_url": "https://api.deepseek.com/v1", "model": "deepseek-chat", "urlMode": "fixed", "keyMode": "require"},
    {"id": "alibaba", "name": "阿里雲 百煉（通義千問・中國）", "category": "Cloud", "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "model": "qwen-plus", "urlMode": "fixed", "keyMode": "require"},
    {"id": "alibaba-intl", "name": "Alibaba Cloud Model Studio（國際）", "category": "Cloud", "base_url": "https://dashscope-intl.aliyuncs.com/compatible-mode/v1", "model": "qwen-plus", "urlMode": "fixed", "keyMode": "require"},
    {"id": "tencent", "name": "騰訊 混元", "category": "Cloud", "base_url": "https://api.hunyuan.cloud.tencent.com/v1", "model": "hunyuan-turbos-latest", "urlMode": "fixed", "keyMode": "require"},
    {"id": "mistral", "name": "Mistral", "category": "Cloud", "base_url": "https://api.mistral.ai/v1", "model": "mistral-small-latest", "urlMode": "fixed", "keyMode": "require"},
    {"id": "moonshot", "name": "Moonshot (Kimi)", "category": "Cloud", "base_url": "https://api.moonshot.ai/v1", "model": "kimi-k2-0905-preview", "urlMode": "fixed", "keyMode": "require"},
    {"id": "openrouter", "name": "OpenRouter", "category": "Cloud", "base_url": "https://openrouter.ai/api/v1", "model": "", "urlMode": "fixed", "keyMode": "require"},
    {"id": "local", "name": "本機 / 自架（Ollama、LM Studio、vLLM…）", "category": "Local", "base_url": "http://localhost:11434/v1", "model": "", "no_key": True, "urlMode": "edit", "keyMode": "optional"},
    {"id": "custom", "name": "自訂（OpenAI 相容）", "category": "Local", "base_url": "", "model": "", "urlMode": "edit", "keyMode": "optional"},
]
NOT_CHAT = llm_provider.NOT_CHAT


def headers(provider: str, key: str) -> dict:
    return llm_provider.headers_for(provider, key)


async def list_models(provider: str, base_url: str, key: str) -> list[str]:
    """GET {base_url}/models -> chat-capable model ids (kept for older callers)."""
    try:
        return await llm_provider.list_remote_models(base_url, key)
    except ValueError as e:
        raise LlmError(str(e)) from e


# NOTE: the memory-only quick-suggest mode (SYSTEM + parse + suggest) was
# removed entirely. Stale model memory cannot keep up with new releases;
# all AI paths now go through live web/TMDB verification (agent / crawler).

def _cfg_from_resolved(r: dict) -> dict:
    s = config.get()
    return {"llm_base_url": r.get("base") or "", "llm_model": r.get("model") or "",
            "llm_key": r.get("key") or "", "llm_provider": r.get("provider") or "",
            "llm_timeout": s.get("llm_timeout") or 60}


def enabled() -> bool:
    """AI usable at all: a provider resolves AND the master switch is on.

    llm_enabled remains the tmm-web behavior switch (docgraphical has no such
    field); provider availability comes from llm_provider.resolve_active().
    """
    s = config.get()
    if not s.get("llm_enabled"):
        return False
    r = llm_provider.resolve_active()
    return bool(r.get("ok") and r.get("base") and r.get("model"))


def build_context(row: dict, kind: str, tried: str) -> str:
    """The clues the model gets: names of the file and its parent folders, what the normal search used,
    runtime, and the other files next to it."""
    p = Path(row["path"] if kind == "movies" else row["dir"])
    parts = [x for x in p.parts[-4:] if x not in ("/", "\\")]
    lines = [f"path (last parts): {' / '.join(parts)}",
             f"kind in the library: {'movie' if kind == 'movies' else 'TV show'}",
             f"the plain search already tried: {tried!r} (found nothing useful)"]
    if row.get("parsed_year") or row.get("year"):
        lines.append(f"year guessed from the name: {row.get('parsed_year') or row.get('year')}")
    if row.get("runtime"):
        lines.append(f"runtime: {row['runtime']} min")
    folder = p.parent if kind == "movies" else p
    try:
        names = sorted(x for x in os.listdir(folder) if not x.startswith("."))
    except OSError:
        names = []
    names = [n for n in names if n != p.name][:10]
    if names:
        lines.append("other files in the same folder: " + "; ".join(names))
    return "\n".join(lines)


def _resolve_cfg(cfg: dict | None) -> dict:
    """cfg override (legacy flat fields, tests, probe) wins; else resolve_active()."""
    if cfg is not None:
        return cfg
    r = llm_provider.resolve_active()
    if not r.get("ok"):
        raise LlmError("還沒設定 LLM 供應商（設定頁 → AI 搜尋輔助 → 服務與模型）")
    return _cfg_from_resolved(r)


async def chat_message(messages: list[dict], max_tokens: int = 2000, cfg: dict | None = None, tools: list[dict] | None = None) -> dict:
    """One /chat/completions call -> the assistant message dict ({"content", "tool_calls"?}).

    `messages` content may be a string or a list of OpenAI content parts
    (text / image_url) for vision calls.
    """
    s = _resolve_cfg(cfg)
    url = (s.get("llm_base_url") or "").rstrip("/") + "/chat/completions"
    hdr = headers(s.get("llm_provider") or "", s.get("llm_key") or "")
    body = {"model": s.get("llm_model") or "", "messages": messages, "temperature": 0, "max_tokens": max_tokens}
    if tools:
        body.update({"tools": tools, "tool_choice": "auto"})
    try:
        async with httpx.AsyncClient(timeout=float(s.get("llm_timeout") or 60)) as c:
            r = await c.post(url, headers=hdr, json=body)
            if r.status_code == 400 and re.search(r"max_completion_tokens|temperature|max_tokens", r.text):
                # newer reasoning models (OpenAI gpt-5 / o-series ...) want max_completion_tokens and no temperature
                body.pop("temperature", None)
                body["max_completion_tokens"] = body.pop("max_tokens")
                r = await c.post(url, headers=hdr, json=body)
    except httpx.HTTPError as e:
        raise LlmError(f"連不上 LLM：{e.__class__.__name__}") from e
    if r.status_code == 401 or r.status_code == 403:
        raise LlmError("LLM 金鑰無效或沒有權限")
    if r.status_code == 404:
        raise LlmError("找不到這個模型或網址（請檢查模型名稱）")
    if r.status_code >= 400:
        raise LlmError(f"LLM 回傳錯誤 {r.status_code}：{r.text[:200]}")
    try:
        return r.json()["choices"][0]["message"] or {}
    except (KeyError, IndexError, ValueError) as e:
        raise LlmError("LLM 回傳格式不對") from e


async def chat(messages: list[dict], max_tokens: int = 2000, cfg: dict | None = None) -> str:
    return (await chat_message(messages, max_tokens, cfg)).get("content") or ""
