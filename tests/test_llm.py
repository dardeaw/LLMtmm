"""LLM helper: provider presets, per-provider key masking in the settings API.

The memory-only quick-suggest parser (llm.parse/llm.suggest) was removed on
purpose; this test now guards that it stays gone.
"""
import importlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def test_quick_suggest_removed_and_presets():
    from app import llm
    assert not hasattr(llm, "suggest") and not hasattr(llm, "parse")
    ids = {p["id"] for p in llm.PROVIDERS}
    assert {"openai", "anthropic", "google", "meta", "xai", "deepseek", "alibaba", "tencent", "custom"} <= ids
    assert all(p["base_url"].startswith("http") for p in llm.PROVIDERS if p["id"] != "custom")
    assert llm.NOT_CHAT.search("text-embedding-3-small") and not llm.NOT_CHAT.search("gpt-5-mini")


def test_profile_keys_are_masked_and_kept(tmp_path, monkeypatch):
    monkeypatch.setenv("TMMWEB_DATA", str(tmp_path / "_data"))
    monkeypatch.setenv("TMM_IMPORT_DIR", str(tmp_path / "_none"))
    from app import config, db as dbm, scanner
    for m in (config, dbm, scanner):
        importlib.reload(m)
    from app import main
    importlib.reload(main)
    from fastapi.testclient import TestClient
    c = TestClient(main.app)
    r = c.put("/api/settings", json={"llm_provider": "openai", "llm_key": "sk-secret-1234",
                                     "llm_profiles": {"openai": {"key": "sk-secret-1234", "model": "gpt-5-mini", "base_url": "https://api.openai.com/v1"},
                                                      "meta": {"key": "meta-key-9999", "model": "muse-ember-1.0", "base_url": ""}}})
    assert r.status_code == 200
    s = r.json()
    assert "secret" not in str(s) and "meta-key" not in str(s)           # never sent back in clear
    assert s["llm_profiles"]["meta"]["key"].endswith("9999") and s["llm_profiles"]["meta"]["key_set"]
    # saving the form again with the masked values must not overwrite the real keys
    c.put("/api/settings", json={"llm_key": s["llm_key"], "llm_profiles": s["llm_profiles"]})
    stored = config.get()
    assert stored["llm_key"] == "sk-secret-1234"
    assert stored["llm_profiles"]["meta"]["key"] == "meta-key-9999"
    _prov = c.get("/api/llm/providers").json()  # docgraphical-style: {providers, presets, current, resolved}
    assert [p["id"] for p in _prov["presets"]][:2] == ["openai", "anthropic"]
    assert "secret" not in str(_prov) and "meta-key" not in str(_prov)
