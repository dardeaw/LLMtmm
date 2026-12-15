"""App-wide LLM provider management for tmm-web (logic ported from dardeaw/docgraphical).

Single LLM infrastructure for the WHOLE APP -- search suggestions, the agent
search and the AI-scrape fallback all resolve their endpoint through
resolve_active(). Nothing reads LLM settings directly any more.

State precedence for "active LLM":
    1. persisted current -> DATA_DIR/llm.json ("current" field)
    2. env fallback      -> TMMWEB_LLM_PROVIDER / TMMWEB_LLM_MODEL / TMMWEB_LLM_BASE / TMMWEB_LLM_KEY
The current selection is persisted server-side so background jobs resolve the
same provider with no browser session in the picture.

There is NO built-in Ollama provider: every provider -- including local
endpoints -- is added by the user through the settings dialog and lives in
the providers file. (The preset list in the UI still offers local templates;
saving one turns it into a file provider.)
"""
from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path
from typing import Any

import httpx

from . import config

_LOCK = threading.Lock()

# ------------------------------------------------------------------ env ----
ENV_PROVIDER = os.environ.get("TMMWEB_LLM_PROVIDER", "").strip().lower()
ENV_MODEL = os.environ.get("TMMWEB_LLM_MODEL", "").strip()
ENV_BASE = os.environ.get("TMMWEB_LLM_BASE", "").rstrip("/")
ENV_KEY = os.environ.get("TMMWEB_LLM_KEY", "")
ENV_CUSTOM_MODEL = os.environ.get("TMMWEB_LLM_CUSTOM_MODEL", "")


def _config_path() -> Path:
    override = os.environ.get("TMMWEB_LLM_FILE")
    if override:
        return Path(override)
    return config.DATA_DIR / "llm.json"


# ----------------------------------------------------------------- files ----
def _load_file() -> dict:
    try:
        d = json.loads(_config_path().read_text(encoding="utf-8"))
        if isinstance(d, dict):
            v = d.get("providers") or []
            return {"providers": [p for p in v if isinstance(p, dict) and p.get("id")],
                    "current": d.get("current") or {}}
    except Exception:
        pass
    return {"providers": [], "current": {}}


def _save_file(data: dict) -> None:
    path = _config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def migrate_legacy() -> None:
    """One-time migration: settings.json llm_* flat fields / llm_profiles -> llm.json.

    Runs lazily on first resolve when llm.json does not exist yet and the
    legacy settings hold an enabled provider. Legacy flat fields stay readable
    afterwards (config.get() still returns them) but are no longer written.
    """
    path = _config_path()
    if path.exists():
        return
    with _LOCK:
        if path.exists():
            return
        s = config.get()
        providers: list[dict] = []
        profiles = s.get("llm_profiles") or {}
        for pid, v in profiles.items():
            if not isinstance(v, dict):
                continue
            providers.append({"id": str(pid).lower(), "label": str(pid),
                              "base": (v.get("base_url") or "").rstrip("/"),
                              "key": v.get("key") or "",
                              "models": [v.get("model")] if v.get("model") else ["default"]})
        cur_provider = (s.get("llm_provider") or "").strip().lower()
        cur_model = (s.get("llm_model") or "").strip()
        cur_base = (s.get("llm_base_url") or "").rstrip("/")
        cur_key = s.get("llm_key") or ""
        if cur_base and cur_provider not in {p["id"] for p in providers}:
            providers.insert(0, {"id": cur_provider or "custom", "label": cur_provider or "custom",
                                 "base": cur_base, "key": cur_key,
                                 "models": [cur_model] if cur_model else ["default"]})
            cur_provider = providers[0]["id"]
        if providers:
            _save_file({"providers": providers,
                        "current": {"provider": cur_provider, "model": cur_model}})


# -------------------------------------------------------------- resolution ----
def get_active() -> dict:
    """Active provider/model ids: persisted current first, env fallback second."""
    migrate_legacy()
    cur = _load_file().get("current") or {}
    return {"provider": (cur.get("provider") or "").strip() or ENV_PROVIDER,
            "model": (cur.get("model") or "").strip() or ENV_MODEL}


def set_active(provider: str, model: str) -> dict:
    migrate_legacy()
    with _LOCK:
        data = _load_file()
        data["current"] = {"provider": (provider or "").strip().lower(),
                           "model": (model or "").strip()}
        _save_file(data)
    return get_active()


def _find(provider_id: str) -> dict | None:
    pid = (provider_id or "").strip().lower()
    if pid == "custom" and ENV_BASE:
        return {"id": "custom", "label": "env custom", "base": ENV_BASE, "key": ENV_KEY,
                "models": [m.strip() for m in ENV_CUSTOM_MODEL.split(",") if m.strip()] or ["default"],
                "proto": "openai", "source": "env"}
    if not pid:
        return None
    for p in _load_file().get("providers", []):
        if str(p.get("id") or "").strip().lower() == pid:
            return {**p, "proto": "openai", "source": "file"}
    return None


def resolve_active() -> dict:
    """Resolve the active LLM into {ok, provider, model, base, key, proto[, error]}.

    Falls back gracefully: missing provider id -> first file provider -> env
    custom. If nothing is configured, ok=False (there is no built-in Ollama
    fallback anymore -- the user must add a provider first).
    key is UNMASKED here (backend consumers need it).
    """
    migrate_legacy()
    cur = get_active()
    pid = (cur.get("provider") or "").strip().lower()
    model = (cur.get("model") or "").strip()
    p = _find(pid)
    if not p:
        files = _load_file().get("providers") or []
        if files:
            p = {**files[0], "proto": "openai", "source": "file"}
        elif ENV_BASE:
            p = {"id": "custom", "label": "env custom", "base": ENV_BASE, "key": ENV_KEY,
                 "models": [m.strip() for m in ENV_CUSTOM_MODEL.split(",") if m.strip()] or ["default"],
                 "proto": "openai", "source": "env"}
        else:
            return {"ok": False, "provider": pid, "model": model, "base": "", "key": "",
                    "proto": "openai", "error": "no LLM provider configured"}
        pid = p.get("id", "")
    if not model:
        model = (p.get("models") or [""])[0]
    return {"ok": True, "provider": p.get("id", pid), "model": model,
            "base": (p.get("base") or "").rstrip("/"), "key": p.get("key") or "",
            "proto": p.get("proto", "openai")}


def headers_for(provider: str, key: str) -> dict:
    h = {"Authorization": "Bearer " + key} if key else {}
    if provider == "anthropic":  # native header too; the OpenAI-compat layer accepts either
        h.update({"x-api-key": key, "anthropic-version": "2023-06-01"})
    return h


# ---------------------------------------------------------------- listing ----
def list_providers() -> dict:
    """env custom + file providers (no built-in Ollama -- removed on purpose)."""
    migrate_legacy()
    out: list[dict] = []
    if ENV_BASE:
        out.append({"id": "custom", "label": f"Custom OpenAI-compatible ({ENV_BASE})",
                    "models": [m.strip() for m in ENV_CUSTOM_MODEL.split(",") if m.strip()] or ["default"],
                    "available": True, "source": "env", "base": ENV_BASE, "key": "***"})
    for p in _load_file().get("providers", []):
        out.append({**p, "source": "file", "available": True,
                    "key": "***" if p.get("key") else ""})
    return {"providers": out, "current": get_active(), "resolved_ok": resolve_active()["ok"]}


# ------------------------------------------------------------------- CRUD ----
def _slug(label: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", str(label or "custom").strip().lower()).strip("-")
    return s or "custom"


def add_provider(label: str, base: str, key: str = "", models: list[str] | None = None) -> dict:
    """Add or update a user provider (persisted to llm.json). Returns the entry (key masked).

    Deliberate deviation from docgraphical's replace semantics: models are
    UNION-accumulated (existing models kept, newly picked one appended,
    de-duplicated, most-recent last) so a provider the user saved with
    muse-ember-1.1 and later re-saved with muse-ember-1.0 keeps BOTH in the
    Active dropdown -- switching back never requires re-adding. Base/key
    follow the latest save (empty key keeps the stored one).
    """
    base = (base or "").rstrip("/")
    if not label or not base:
        raise ValueError("供應商名稱與 Base URL 不可為空")
    migrate_legacy()
    with _LOCK:
        data = _load_file()
        providers = data["providers"]
        pid = _slug(label)
        clean = [str(m).strip() for m in (models or []) if str(m).strip()] or ["default"]
        entry = {"id": pid, "label": label.strip(), "base": base, "key": key or "", "models": clean}
        idx = next((i for i, p in enumerate(providers)
                    if p.get("id") == pid or p.get("label") == label.strip()), None)
        if idx is not None:
            old = providers[idx]
            if not key and old.get("key"):
                entry["key"] = old["key"]
            merged = [m for m in (old.get("models") or []) if m and m != "default"]
            for m in clean:
                if m not in merged:
                    merged.append(m)
            entry["models"] = merged or clean
            providers[idx] = entry
        else:
            providers.append(entry)
        data["providers"] = providers
        _save_file(data)
    return {**entry, "key": "***" if entry["key"] else ""}


def delete_provider(pid: str) -> bool:
    """Delete a file-based user provider. Env ones are protected."""
    with _LOCK:
        data = _load_file()
        kept = [p for p in data["providers"] if p.get("id") != pid]
        if len(kept) == len(data["providers"]):
            return False
        data["providers"] = kept
        if (data.get("current") or {}).get("provider") == pid:
            data["current"] = {}
        _save_file(data)
    return True


# ------------------------------------------------------------ connectivity ----
NOT_CHAT = re.compile(r"(?i)embed|whisper|tts|dall-e|imagen|moderation|rerank|audio|transcri|realtime|speech|"
                      r"video|veo|aqa|guard|ocr")  # NOTE: vision-preview kept -- vision is wanted here


async def list_remote_models(base: str, key: str = "") -> list[str]:
    """GET <base>/models (and <base>/v1/models fallback) -> chat-capable model ids."""
    base = (base or "").rstrip("/")
    if not base:
        raise ValueError("Base URL 不可為空")
    is_anthropic = "anthropic.com" in base or "claude" in base.lower()
    hdr = headers_for("anthropic" if is_anthropic else "", key or "")
    urls = [base + "/models"] if base.endswith("/models") else [base + "/models"]
    if not base.endswith("/v1") and not base.endswith("/models"):
        urls.append(base + "/v1/models")
    last_err: Exception | None = None
    for url in dict.fromkeys(urls):
        try:
            async with httpx.AsyncClient(timeout=20) as c:
                r = await c.get(url, headers=hdr,
                                params={"limit": 1000} if is_anthropic else None)
            if r.status_code in (401, 403):
                raise ValueError("金鑰無效或沒有權限")
            if r.status_code >= 400:
                continue
            j = r.json()
            items = j.get("data") if isinstance(j, dict) else j
            if not items and isinstance(j, dict):
                items = j.get("models")
            ids = [str(x.get("id") or x.get("name") or "").removeprefix("models/")
                   if isinstance(x, dict) else str(x) for x in items or []]
            ids = sorted({i for i in ids if i and not NOT_CHAT.search(i)})
            if ids:
                return ids
        except ValueError:
            raise
        except Exception as e:  # noqa: BLE001 - try next url
            last_err = e
    if is_anthropic:
        return ["claude-3-7-sonnet-latest", "claude-3-5-sonnet-latest",
                "claude-3-5-haiku-latest", "claude-3-opus-latest"]
    raise ValueError(f"連不上 {base}：{last_err.__class__.__name__ if last_err else 'no models'}") from last_err


async def test_provider(pid: str) -> dict:
    """Connectivity test: GET <base>/models. Returns {ok, info|error}."""
    p = _find(pid)
    if not p:
        return {"ok": False, "error": f"找不到供應商 {pid}"}
    try:
        models = await list_remote_models(p.get("base") or "", p.get("key") or "")
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e) or e.__class__.__name__}
    if models:
        return {"ok": True, "info": f"{len(models)} 個模型：{'、'.join(models[:8])}"}
    return {"ok": True, "info": "連通（無模型列表）"}


def opencode_presets() -> list[dict]:
    """Parse local opencode config to discover configured providers & models.

    Returns [] when no opencode config exists (e.g. inside the NAS container).
    """
    presets: list[dict] = []
    home = Path(os.path.expanduser("~"))
    candidates = [home / ".config" / "opencode" / "opencode.jsonc",
                  home / ".config" / "opencode" / "opencode.json"]
    target = next((p for p in candidates if p.exists()), None)
    if not target:
        return presets
    try:
        text = target.read_text(encoding="utf-8")
        lines = [l for l in text.splitlines() if not l.strip().startswith("//")]
        clean = "\n".join(lines)
        clean = re.sub(r"/\*.*?\*/", "", clean, flags=re.DOTALL)
        clean = re.sub(r",\s*([\]}])", r"\1", clean)
        data = json.loads(clean, strict=False)
        for pid, pdata in (data.get("provider") or {}).items():
            opts = pdata.get("options") or {}
            models = list((pdata.get("models") or {}).keys())
            presets.append({
                "id": f"opencode_{pid}",
                "label": f"{pdata.get('name') or pid} (Opencode)",
                "category": "Local",
                "base": opts.get("baseURL") or opts.get("base") or "",
                "key": opts.get("apiKey") or opts.get("key") or "",
                "models": models,
                "suggest": models,
                "urlMode": "edit",
                "keyMode": "optional",
                "source": "opencode",
            })
    except Exception:
        return []
    return presets
