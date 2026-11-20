"""Tiny in-process background task tracker (single uvicorn worker, so state lives in memory)."""
from __future__ import annotations

import asyncio
import itertools
import logging
import time
import traceback
from dataclasses import dataclass, field

log = logging.getLogger("tmmweb.tasks")
_ids = itertools.count(1)


@dataclass
class Task:
    name: str
    kind: str = ""
    id: int = field(default_factory=lambda: next(_ids))
    total: int = 0
    done: int = 0
    status: str = "running"  # running | done | error | cancelled
    message: str = ""
    result: dict | None = None
    started: float = field(default_factory=time.time)
    finished: float | None = None
    cancelled: bool = False
    errors: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {k: getattr(self, k) for k in ("id", "name", "kind", "total", "done", "status", "message",
                                              "result", "started", "finished", "errors")}


class TaskManager:
    def __init__(self, keep: int = 30):
        self.tasks: list[Task] = []
        self.keep = keep
        self._refs: set[asyncio.Task] = set()

    def running(self, kind: str) -> Task | None:
        return next((t for t in self.tasks if t.kind == kind and t.status == "running"), None)

    def start(self, name: str, kind: str, coro_fn) -> Task:
        """coro_fn(task) -> awaitable returning a result dict."""
        t = Task(name=name, kind=kind)
        self.tasks.insert(0, t)
        del self.tasks[self.keep:]

        async def runner():
            try:
                t.result = await coro_fn(t)
                t.status = "cancelled" if t.cancelled else "done"
            except Exception as e:  # noqa: BLE001
                log.error("task %s failed\n%s", name, traceback.format_exc())
                t.status = "error"
                t.message = f"{type(e).__name__}: {e}"
            finally:
                t.finished = time.time()

        at = asyncio.create_task(runner())
        self._refs.add(at)
        at.add_done_callback(self._refs.discard)
        return t

    def get(self, tid: int) -> Task | None:
        return next((t for t in self.tasks if t.id == tid), None)


manager = TaskManager()
