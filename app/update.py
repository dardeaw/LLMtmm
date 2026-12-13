"""Self-update: detect newer GitHub release tags and fast-forward a git checkout to them.

Ported from OpenCodeMgr's src/services/update-service.mjs (same semantics):
- local version comes from version.txt at the repo root, re-read on every check
  (so it reflects an applied update immediately, needsRestart still applies)
- remote tags: prefer `gh api repos/<owner>/<repo>/tags --paginate`, fall back to
  `git ls-remote --tags origin`, then (Docker has neither gh nor git) the public
  GitHub REST API -- unauthenticated, which works once the repo is public
- semver tags may carry a `v`, `mbufo-v` or `llmtmm-v` prefix; newest wins
- auto-apply is only offered on a clean git checkout: fetch --tags, verify the
  tag, `merge --ff-only`, never a forced/reset update
- restart: systemd unit -> systemctl restart; otherwise detached respawn of the
  uvicorn command line, then exit (mirrors OpenCodeMgr's standalone path)
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent          # repo root (version.txt lives here)
VERSION_FILE = ROOT / "version.txt"
DEFAULT_REPO = "dardeaw/LLMtmm"                          # canonical repo when no git remote / env is set
CHECK_TTL = 3600                                         # seconds to reuse a check result
_cache: dict = {"at": 0.0, "info": None}
_PREFIX = re.compile(r"^(?:mbufo-|llmtmm-)?v?", re.I)
_GH_REPO = re.compile(r"github\.com[:/](.+?)/(.+?)(?:\.git)?$", re.I)


def get_local_version(version_file=None) -> str:
    """Version currently on disk (version.txt; LLMTMM_VERSION is only a fallback)."""
    try:
        text = Path(version_file or VERSION_FILE).read_text(encoding="utf-8").strip()
        return text.splitlines()[0].strip() or "0.0.0"
    except Exception:
        return os.environ.get("LLMTMM_VERSION") or "0.0.0"


def parse_semver(v) -> list[int] | None:
    """Parse "1.9.0" / "v1.9.0" / "mbufo-v1.9.0" -> [1, 9, 0]. Non-numeric -> None."""
    if not v:
        return None
    core = _PREFIX.sub("", str(v), count=1).split("-")[0]
    try:
        parts = [int(n) for n in core.split(".")]
    except ValueError:
        return None
    while len(parts) < 3:
        parts.append(0)
    return parts[:3]


def compare_semver(a, b) -> int:
    """ >0 if a>b, <0 if a<b, 0 if equal. Unparseable sorts lowest."""
    pa, pb = parse_semver(a), parse_semver(b)
    if pa is None and pb is None:
        return 0
    if pa is None:
        return -1
    if pb is None:
        return 1
    return (pa > pb) - (pa < pb)


def parse_github_url(url: str) -> tuple[str | None, str | None]:
    m = _GH_REPO.search(url or "")
    return (m.group(1), m.group(2)) if m else (None, None)


def _run(argv: list[str], timeout: int = 20) -> str:
    r = subprocess.run(argv, cwd=str(ROOT), capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout or "").strip()[:300])
    return r.stdout.strip()


def _git(args: list[str], timeout: int = 20) -> str:
    return _run(["git", *args], timeout=timeout)


def _is_git_checkout() -> bool:
    return (ROOT / ".git").exists() and shutil.which("git") is not None


def _dirty() -> bool:
    try:
        return bool(_git(["status", "--porcelain"]))
    except Exception:
        return False


def _repo_info() -> tuple[str | None, str | None]:
    """env LLMTMM_UPDATE_REPO (owner/repo) > git remote origin > canonical default."""
    env = (os.environ.get("LLMTMM_UPDATE_REPO") or "").strip()
    if "/" in env:
        owner, _, repo = env.partition("/")
        if owner and repo:
            return owner, repo.removesuffix(".git")
    if _is_git_checkout():
        try:
            owner, repo = parse_github_url(_git(["config", "--get", "remote.origin.url"]))
            if owner and repo:
                return owner, repo
        except Exception:
            pass
    owner, _, repo = DEFAULT_REPO.partition("/")
    return owner, repo


def _tags_via_gh(owner, repo) -> list[str]:
    out = _run(["gh", "api", f"repos/{owner}/{repo}/tags", "--paginate"], timeout=20)
    arr = json.loads(out)
    return [t["name"] for t in arr if isinstance(t, dict) and t.get("name")] if isinstance(arr, list) else []


def _tags_via_git() -> list[str]:
    out = _git(["ls-remote", "--tags", "origin"])
    tags = []
    for line in out.splitlines():
        m = re.search(r"refs/tags/(.+?)(\^\{\})?$", line)
        if m:
            tags.append(m.group(1))
    return tags


def _tags_via_rest(owner, repo) -> list[str]:
    """Public GitHub REST fallback (Docker images ship neither gh nor git)."""
    tags, page = [], 1
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "LLMtmm-update-check"}
    token = os.environ.get("LLMTMM_UPDATE_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    with httpx.Client(timeout=20, headers=headers) as c:
        while page <= 3:                                   # <=300 tags is plenty for this app
            r = c.get(f"https://api.github.com/repos/{owner}/{repo}/tags", params={"per_page": 100, "page": page})
            if r.status_code != 200:
                return tags
            batch = r.json()
            if not isinstance(batch, list) or not batch:
                break
            tags += [t["name"] for t in batch if isinstance(t, dict) and t.get("name")]
            if len(batch) < 100:
                break
            page += 1
    return tags


def list_remote_tags(owner=None, repo=None) -> list[str]:
    """gh api -> git ls-remote -> public REST, first non-empty source wins."""
    owner, repo = (owner, repo) if owner and repo else _repo_info()
    if shutil.which("gh"):
        try:
            tags = _tags_via_gh(owner, repo)
            if tags:
                return tags
        except Exception:
            pass
    if _is_git_checkout():
        try:
            tags = _tags_via_git()
            if tags:
                return tags
        except Exception:
            pass
    try:
        return _tags_via_rest(owner, repo)
    except Exception:
        return []


def check_for_update(force: bool = False) -> dict:
    """Newest semver tag vs version.txt. Result is cached for CHECK_TTL seconds."""
    if not force and _cache["info"] is not None and time.monotonic() - _cache["at"] < CHECK_TTL:
        return _cache["info"]
    current = get_local_version()
    owner, repo = _repo_info()
    tags = [t for t in list_remote_tags(owner, repo) if parse_semver(t) is not None]
    if not tags:
        info = {"ok": True, "hasUpdate": False, "current": current, "latest": current,
                "canAutoUpdate": False, "dirty": False, "reason": "no-tags", "owner": owner, "repo": repo}
        _cache.update(at=time.monotonic(), info=info)
        return info
    latest = tags[0]
    for t in tags:
        if compare_semver(t, latest) > 0:
            latest = t
    in_git = _is_git_checkout()
    dirty = _dirty() if in_git else False
    has_update = compare_semver(latest, current) > 0
    can_auto = has_update and in_git and not dirty
    reason = None
    if has_update and not can_auto:
        reason = "dirty-worktree" if dirty else "no-git-checkout"
    info = {"ok": True, "hasUpdate": has_update, "current": current, "latest": latest,
            "canAutoUpdate": can_auto, "dirty": dirty, "reason": reason, "owner": owner, "repo": repo}
    _cache.update(at=time.monotonic(), info=info)
    return info


def apply_update(target_tag=None) -> dict:
    """Fast-forward the current checkout to a newer tag. Does NOT restart the server."""
    info = check_for_update(force=True)
    if not info["hasUpdate"]:
        return {"ok": False, "error": "already-latest", "current": info["current"]}
    if info["dirty"]:
        return {"ok": False, "error": "dirty-worktree"}
    if not _is_git_checkout():
        return {"ok": False, "error": "no-git-checkout", "current": info["current"]}
    tag = target_tag or info["latest"]
    if parse_semver(tag) is None or not re.fullmatch(r"[\w][\w./-]*", tag or ""):
        return {"ok": False, "error": "tag-not-found", "tag": tag}
    try:
        _git(["fetch", "origin", "--tags", "--prune"], timeout=60)
    except Exception as e:
        return {"ok": False, "error": "fetch-failed", "detail": str(e)}
    try:
        _git(["rev-parse", "--verify", f"refs/tags/{tag}"])
    except Exception:
        return {"ok": False, "error": "tag-not-found", "tag": tag}
    try:
        _git(["merge", "--ff-only", f"refs/tags/{tag}"], timeout=60)
    except Exception as e:
        return {"ok": False, "error": "not-fast-forward", "detail": str(e), "tag": tag}
    _cache["info"] = None
    return {"ok": True, "updated": True, "from": info["current"], "to": get_local_version(),
            "tag": tag, "needsRestart": True}


# --------------------------------------------------------------------------- restart

def detect_supervisor() -> str:
    if os.environ.get("INVOCATION_ID") or os.environ.get("SYSTEMD_EXEC_PID"):
        return "systemd"
    return "standalone"


def _systemd_unit() -> str | None:
    try:
        m = re.search(r"/([^/]+)\.service", Path("/proc/self/cgroup").read_text(encoding="utf-8"))
        return f"{m.group(1)}.service" if m else None
    except Exception:
        return None


def restart_server(schedule_exit: bool = True) -> dict:
    """systemd -> systemctl restart <unit>; standalone -> detached respawn, then exit."""
    mode = detect_supervisor()
    if mode == "systemd":
        unit = _systemd_unit()
        if not unit:
            return {"ok": False, "error": "systemd-unit-unknown", "mode": mode}
        try:
            subprocess.Popen(["systemctl", "restart", unit], start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return {"ok": True, "mode": mode, "detail": f"systemctl restart {unit}"}
        except Exception as e:
            return {"ok": False, "error": "systemd-restart-failed", "detail": str(e), "mode": mode}
    argv = list(sys.argv)
    if not any("uvicorn" in a for a in argv[:3]):
        return {"ok": False, "error": "standalone-unsupported",
                "detail": "respawn needs a uvicorn command line (sys.argv)", "mode": mode}

    def spawn():
        return subprocess.Popen(argv, cwd=str(ROOT), env=dict(os.environ), start_new_session=True,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    if schedule_exit:
        # Spawn *after* a beat, then exit immediately: the child spends ~1s importing
        # uvicorn before binding, by which time this process is gone -- no port race.
        def spawn_then_exit():
            try:
                spawn()
            finally:
                os._exit(0)

        threading.Timer(1.0, spawn_then_exit).start()
        return {"ok": True, "mode": mode, "detail": "detached-respawn-scheduled"}
    try:
        child = spawn()
    except Exception as e:
        return {"ok": False, "error": "respawn-failed", "detail": str(e), "mode": mode}
    return {"ok": True, "mode": mode, "detail": "detached-respawn", "pid": child.pid}
