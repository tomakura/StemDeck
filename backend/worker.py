"""Single background worker for GPU / CPU heavy jobs.

Jobs run off the request threads so separation or rendering never blocks the
API or the GUI. Each job gets a cancel Event it should check between units of
work; cancelling only sets the flag (a native call cannot be interrupted).
"""
from __future__ import annotations

import itertools
import queue
import threading
import traceback
from dataclasses import dataclass, field
from typing import Any, Callable

from .events import EventBus


@dataclass
class Job:
    id: int
    kind: str
    fn: Callable[["Job"], Any]
    bus: EventBus
    cancel: threading.Event = field(default_factory=threading.Event)

    def progress(self, value: float, **extra: Any) -> None:
        self.bus.publish({"type": "job", "id": self.id, "kind": self.kind,
                          "state": "running", "progress": value, **extra})


class Worker:
    # Shared by all workers: job events go out on one bus, so ids must be unique.
    _ids = itertools.count(1)

    def __init__(self, bus: EventBus, name: str = "stemdeck-worker") -> None:
        self.bus = bus
        self._q: queue.Queue[Job | None] = queue.Queue()
        self._jobs: dict[int, Job] = {}
        self._thread = threading.Thread(target=self._run, name=name, daemon=True)
        self._thread.start()

    def submit(self, kind: str, fn: Callable[[Job], Any]) -> Job:
        job = Job(next(self._ids), kind, fn, self.bus)
        self._jobs[job.id] = job
        self.bus.publish({"type": "job", "id": job.id, "kind": kind, "state": "queued"})
        self._q.put(job)
        return job

    def cancel(self, job_id: int) -> bool:
        job = self._jobs.get(job_id)
        if job is None:
            return False
        job.cancel.set()
        return True

    def stop(self) -> None:
        for job in list(self._jobs.values()):
            job.cancel.set()
        self._q.put(None)
        self._thread.join(timeout=5)

    def _run(self) -> None:
        while (job := self._q.get()) is not None:
            if job.cancel.is_set():
                self._finish(job, "cancelled")
                continue
            try:
                result = job.fn(job)
                self._finish(job, "cancelled" if job.cancel.is_set() else "done", result=result)
            except Exception as e:  # report, keep worker alive
                traceback.print_exc()
                self._finish(job, "error", error=str(e))

    def _finish(self, job: Job, state: str, **extra: Any) -> None:
        self._jobs.pop(job.id, None)
        self.bus.publish({"type": "job", "id": job.id, "kind": job.kind, "state": state, **extra})
