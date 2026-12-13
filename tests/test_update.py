"""Self-update (app/update.py, ported from OpenCodeMgr): semver/tag parsing, check, ff-only apply, restart."""
import importlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def _fresh(monkeypatch, tmp_path, version="0.1.0"):
    vf = tmp_path / "version.txt"
    vf.write_text(version + "\n", encoding="utf-8")
    monkeypatch.setenv("TMMWEB_DATA", str(tmp_path / "_data"))
    monkeypatch.setenv("TMM_IMPORT_DIR", str(tmp_path / "_none"))
    monkeypatch.delenv("LLMTMM_UPDATE_REPO", raising=False)
    from app import update as upd
    importlib.reload(upd)
    monkeypatch.setattr(upd, "VERSION_FILE", vf)
    return upd, vf


def test_parse_and_compare_semver():
    from app import update as upd
    assert upd.parse_semver("1.9.0") == [1, 9, 0]
    assert upd.parse_semver("v1.9.0") == [1, 9, 0]
    assert upd.parse_semver("mbufo-v1.9.0") == [1, 9, 0]      # OpenCodeMgr tag style
    assert upd.parse_semver("llmtmm-v1.9.0") == [1, 9, 0]
    assert upd.parse_semver("1.2") == [1, 2, 0]
    assert upd.parse_semver("v1.2.3-beta") == [1, 2, 3]       # prerelease suffix dropped, like the JS
    assert upd.parse_semver("nightly") is None
    assert upd.parse_semver("") is None and upd.parse_semver(None) is None
    assert upd.compare_semver("v0.10.0", "0.9.9") > 0
    assert upd.compare_semver("mbufo-v1.0.0", "1.0.0") == 0
    assert upd.compare_semver("bad", "0.0.1") < 0


def test_local_version_rereads_file_after_update(tmp_path, monkeypatch):
    upd, vf = _fresh(monkeypatch, tmp_path, "0.1.0")
    assert upd.get_local_version() == "0.1.0"
    vf.write_text("0.2.0\n", encoding="utf-8")                # what a ff-only apply leaves behind
    assert upd.get_local_version() == "0.2.0"                 # auto-reflected, no stale cache
    monkeypatch.setattr(upd, "VERSION_FILE", tmp_path / "missing.txt")
    monkeypatch.setenv("LLMTMM_VERSION", "9.9.9")
    assert upd.get_local_version() == "9.9.9"


def test_check_picks_newest_tag_and_no_tags(tmp_path, monkeypatch):
    upd, _ = _fresh(monkeypatch, tmp_path)
    monkeypatch.setattr(upd, "list_remote_tags", lambda owner=None, repo=None: ["v0.1.0", "nightly", "mbufo-v0.3.0", "v0.2.0"])
    monkeypatch.setattr(upd, "_is_git_checkout", lambda: False)
    info = upd.check_for_update(force=True)
    assert info["ok"] and info["hasUpdate"] and info["latest"] == "mbufo-v0.3.0" and info["current"] == "0.1.0"
    assert not info["canAutoUpdate"] and info["reason"] == "no-git-checkout"   # Docker-like: check only

    upd._cache["info"] = None
    monkeypatch.setattr(upd, "list_remote_tags", lambda owner=None, repo=None: [])
    info = upd.check_for_update(force=True)
    assert not info["hasUpdate"] and info["latest"] == info["current"] and info["reason"] == "no-tags"

    upd._cache["info"] = None
    monkeypatch.setattr(upd, "list_remote_tags", lambda owner=None, repo=None: ["v0.1.0"])
    assert not upd.check_for_update(force=True)["hasUpdate"]                   # equal is not an update


def test_check_dirty_blocks_autoupdate(tmp_path, monkeypatch):
    upd, _ = _fresh(monkeypatch, tmp_path)
    monkeypatch.setattr(upd, "list_remote_tags", lambda owner=None, repo=None: ["v0.2.0"])
    monkeypatch.setattr(upd, "_is_git_checkout", lambda: True)
    monkeypatch.setattr(upd, "_dirty", lambda: True)
    info = upd.check_for_update(force=True)
    assert info["hasUpdate"] and info["dirty"] and not info["canAutoUpdate"] and info["reason"] == "dirty-worktree"


def test_apply_ff_only_flow_and_guards(tmp_path, monkeypatch):
    upd, vf = _fresh(monkeypatch, tmp_path)
    calls = []

    def fake_git(args, timeout=20):
        calls.append(args)
        if args[:1] == ["merge"]:
            vf.write_text("0.2.0\n", encoding="utf-8")        # checkout moved to the tag
        return ""

    monkeypatch.setattr(upd, "_is_git_checkout", lambda: True)
    monkeypatch.setattr(upd, "_git", fake_git)
    monkeypatch.setattr(upd, "check_for_update", lambda force=False: {
        "ok": True, "hasUpdate": True, "current": "0.1.0", "latest": "v0.2.0",
        "canAutoUpdate": True, "dirty": False, "reason": None, "owner": "dardeaw", "repo": "LLMtmm"})
    res = upd.apply_update()
    assert res == {"ok": True, "updated": True, "from": "0.1.0", "to": "0.2.0", "tag": "v0.2.0", "needsRestart": True}
    assert calls == [["fetch", "origin", "--tags", "--prune"],
                     ["rev-parse", "--verify", "refs/tags/v0.2.0"],
                     ["merge", "--ff-only", "refs/tags/v0.2.0"]]

    calls.clear()
    monkeypatch.setattr(upd, "check_for_update", lambda force=False: {
        "ok": True, "hasUpdate": True, "current": "0.1.0", "latest": "v0.2.0",
        "canAutoUpdate": False, "dirty": True, "reason": "dirty-worktree"})
    assert upd.apply_update()["error"] == "dirty-worktree" and calls == []      # never touches git when dirty

    monkeypatch.setattr(upd, "check_for_update", lambda force=False: {
        "ok": True, "hasUpdate": False, "current": "0.2.0", "latest": "v0.2.0", "canAutoUpdate": False, "dirty": False})
    assert upd.apply_update()["error"] == "already-latest"


def test_restart_standalone_respawns_uvicorn(tmp_path, monkeypatch):
    upd, _ = _fresh(monkeypatch, tmp_path)
    spawned = {}

    class FakePopen:
        pid = 4242

        def __init__(self, argv, **kw):
            spawned["argv"], spawned["kw"] = argv, kw

    monkeypatch.delenv("INVOCATION_ID", raising=False)
    monkeypatch.delenv("SYSTEMD_EXEC_PID", raising=False)
    monkeypatch.setattr(sys, "argv", ["uvicorn", "app.main:app", "--port", "4100"])
    monkeypatch.setattr(upd.subprocess, "Popen", FakePopen)
    res = upd.restart_server(schedule_exit=False)
    assert res["ok"] and res["mode"] == "standalone" and res["pid"] == 4242
    assert spawned["argv"][:2] == ["uvicorn", "app.main:app"] and spawned["kw"]["start_new_session"]


def test_update_api_endpoints(tmp_path, monkeypatch):
    upd, _ = _fresh(monkeypatch, tmp_path)
    from app import main
    importlib.reload(main)
    from fastapi.testclient import TestClient
    c = TestClient(main.app)
    assert c.get("/api/version").json() == {"version": "0.1.0"}
    assert c.get("/api/health").json()["version"] == "0.1.0"
    monkeypatch.setattr(upd, "list_remote_tags", lambda owner=None, repo=None: ["v0.2.0"])
    monkeypatch.setattr(upd, "_is_git_checkout", lambda: False)
    upd._cache["info"] = None
    info = c.get("/api/check-update?force=1").json()
    assert info["hasUpdate"] and info["current"] == "0.1.0" and info["latest"] == "v0.2.0" and not info["canAutoUpdate"]
