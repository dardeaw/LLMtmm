"""Optional LLM helper for the TMDB search: when the normal search finds nothing, ask an OpenAI-compatible chat model
to GUESS better search strings from the file/folder names. It never picks the result: every suggestion is searched on
TMDB and the candidates go to the usual chooser, where the user confirms."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

import httpx

from . import config


class LlmError(Exception):
    pass


# Cloud providers with an OpenAI-compatible /chat/completions + /models endpoint (the URL stays editable in the UI).
PROVIDERS = [
    {"id": "openai", "name": "OpenAI", "base_url": "https://api.openai.com/v1", "model": "gpt-5-mini"},
    {"id": "anthropic", "name": "Anthropic (Claude)", "base_url": "https://api.anthropic.com/v1", "model": "claude-haiku-4-5"},
    {"id": "google", "name": "Google (Gemini)", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai", "model": "gemini-2.5-flash"},
    {"id": "meta", "name": "Meta (Muse)", "base_url": "https://api.meta.ai/v1", "model": "muse-ember-1.0"},
    {"id": "xai", "name": "xAI (Grok)", "base_url": "https://api.x.ai/v1", "model": "grok-4-fast"},
    {"id": "deepseek", "name": "DeepSeek", "base_url": "https://api.deepseek.com/v1", "model": "deepseek-chat"},
    {"id": "alibaba", "name": "阿里雲 百煉（通義千問・中國）", "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "model": "qwen-plus"},
    {"id": "alibaba-intl", "name": "Alibaba Cloud Model Studio（國際）", "base_url": "https://dashscope-intl.aliyuncs.com/compatible-mode/v1", "model": "qwen-plus"},
    {"id": "tencent", "name": "騰訊 混元", "base_url": "https://api.hunyuan.cloud.tencent.com/v1", "model": "hunyuan-turbos-latest"},
    {"id": "mistral", "name": "Mistral", "base_url": "https://api.mistral.ai/v1", "model": "mistral-small-latest"},
    {"id": "moonshot", "name": "Moonshot (Kimi)", "base_url": "https://api.moonshot.ai/v1", "model": "kimi-k2-0905-preview"},
    {"id": "openrouter", "name": "OpenRouter", "base_url": "https://openrouter.ai/api/v1", "model": ""},
    {"id": "local", "name": "本機 / 自架（Ollama、LM Studio、vLLM…）", "base_url": "http://localhost:11434/v1", "model": "", "no_key": True},
    {"id": "custom", "name": "自訂（OpenAI 相容）", "base_url": "", "model": ""},
]
NOT_CHAT = re.compile(r"(?i)embed|whisper|tts|dall-e|image|imagen|moderation|rerank|audio|transcri|realtime|speech|"
                      r"video|veo|sora|vision-preview|aqa|guard|ocr")


def headers(provider: str, key: str) -> dict:
    h = {"Authorization": "Bearer " + key} if key else {}
    if provider == "anthropic":  # native header too; the OpenAI-compat layer accepts either
        h.update({"x-api-key": key, "anthropic-version": "2023-06-01"})
    return h


async def list_models(provider: str, base_url: str, key: str) -> list[str]:
    """GET {base_url}/models -> chat-capable model ids (the list the settings page offers)."""
    if not base_url:
        raise LlmError("請先填服務網址")
    url = base_url.rstrip("/") + "/models"
    try:
        async with httpx.AsyncClient(timeout=30) as c:
            r = await c.get(url, headers=headers(provider, key), params={"limit": 1000} if provider == "anthropic" else None)
    except httpx.HTTPError as e:
        raise LlmError(f"連不上 {base_url}：{e.__class__.__name__}") from e
    if r.status_code in (401, 403):
        raise LlmError("金鑰無效或沒有權限")
    if r.status_code >= 400:
        raise LlmError(f"服務回傳錯誤 {r.status_code}（這個服務可能不提供模型清單，請直接輸入模型名稱）")
    try:
        j = r.json()
        items = j.get("data") if isinstance(j, dict) else j
        ids = [str(x.get("id") or x.get("name") or "").removeprefix("models/") if isinstance(x, dict) else str(x) for x in items or []]
    except (ValueError, AttributeError) as e:
        raise LlmError("模型清單格式不對") from e
    return sorted({i for i in ids if i and not NOT_CHAT.search(i)})


SYSTEM = (
    "You help identify movies and TV shows from messy media file names, to search them on TMDB. "
    "The names may be Chinese, Japanese, Korean or English, may contain release-group tags, resolutions, "
    "'special'/'OVA' words, or be only a part of the real title. "
    "Reply with ONE JSON object and nothing else: "
    '{"type":"movie"|"tv","queries":[{"query":"...","year":1994|null}]}. '
    "Give 3 to 5 different TMDB search strings, best first: the original-language title, the English title, "
    "the Traditional Chinese title when you know it, and a shorter core of the title. "
    "year is the release year if you are fairly sure, else null. Never invent TMDB ids. "
    "If you cannot tell, return fewer queries rather than random ones."
)


def enabled() -> bool:
    s = config.get()
    no_key = (s.get("llm_provider") == "local")
    return bool(s.get("llm_enabled") and (s.get("llm_key") or no_key) and s.get("llm_base_url") and s.get("llm_model"))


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


def parse(text: str) -> tuple[str | None, list[dict]]:
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return None, []
    try:
        d = json.loads(m.group(0))
    except ValueError:
        return None, []
    out, seen = [], set()
    for q in d.get("queries") or []:
        s = str(q.get("query") if isinstance(q, dict) else q or "").strip()
        if s and s.lower() not in seen:
            seen.add(s.lower())
            y = q.get("year") if isinstance(q, dict) else None
            out.append({"query": s, "year": int(y) if str(y or "").isdigit() else None})
    typ = d.get("type") if d.get("type") in ("movie", "tv") else None
    return typ, out[:5]


async def chat_message(messages: list[dict], max_tokens: int = 2000, cfg: dict | None = None, tools: list[dict] | None = None) -> dict:
    """One /chat/completions call -> the assistant message dict ({"content", "tool_calls"?})."""
    s = cfg or config.get()
    url = s["llm_base_url"].rstrip("/") + "/chat/completions"
    hdr = headers(s.get("llm_provider") or "", s.get("llm_key") or "")
    body = {"model": s["llm_model"], "messages": messages, "temperature": 0, "max_tokens": max_tokens}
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
        raise LlmError(f"LLM 回傳錯誤 {r.status_code}：{r.text[:120]}")
    try:
        return r.json()["choices"][0]["message"] or {}
    except (KeyError, IndexError, ValueError) as e:
        raise LlmError("LLM 回傳格式不對") from e


async def chat(messages: list[dict], max_tokens: int = 2000, cfg: dict | None = None) -> str:
    return (await chat_message(messages, max_tokens, cfg)).get("content") or ""

async def suggest(row: dict, kind: str, tried: str) -> tuple[str | None, list[dict]]:
    text = await chat([{"role": "system", "content": SYSTEM},
                       {"role": "user", "content": build_context(row, kind, tried)}])
    typ, qs = parse(text)
    return typ, [q for q in qs if q["query"].lower() != tried.lower()]
