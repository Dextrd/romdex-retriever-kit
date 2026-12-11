"""Fetches in flight. The only state a retriever keeps between calls."""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Callable

Work = Callable[["Job"], list[dict[str, Any]]]
"""A fetch's work: it writes the files into staging and returns them, each as `fetched()` describes it."""


class Cancelled(Exception):
    """Raised by `Job.check()` once Romdex has cancelled the job."""


@dataclass
class Job:
    """One fetch. Its work sets `progress`, from 0 to 1, as it goes, and calls `check()` between steps."""

    id: str
    state: str = "queued"
    progress: float | None = None
    files: list[dict[str, Any]] | None = None
    error: str | None = None
    cancelled: threading.Event = field(default_factory=threading.Event)
    finished_at: float | None = None

    def status(self) -> dict[str, Any]:
        """The contract's fetch status."""
        body: dict[str, Any] = {"jobId": self.id, "state": self.state}
        if self.progress is not None:
            body["progress"] = round(self.progress, 3)
        if self.files is not None:
            body["files"] = self.files
        if self.error:
            body["error"] = self.error
        return body

    def check(self) -> None:
        """Raises `Cancelled` if Romdex cancelled the job; long-running work calls this between steps."""
        if self.cancelled.is_set():
            raise Cancelled()


class Jobs:
    """Fetches in flight, run on a small thread pool. Finished jobs are forgotten after `keep_seconds`."""

    def __init__(self, workers: int, keep_seconds: float = 3600):
        self._pool = ThreadPoolExecutor(max_workers=max(1, workers))
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()
        self._keep = keep_seconds

    def start(self, job_id: str, work: Work) -> Job:
        """Starts the work as the job, or returns the job if Romdex asked for it already."""
        with self._lock:
            self._forget_old()
            if job_id in self._jobs:
                return self._jobs[job_id]
            job = self._jobs[job_id] = Job(job_id)
        self._pool.submit(self._run, job, work)
        return job

    def running(self) -> set[str]:
        """The IDs of the jobs queued or running."""
        with self._lock:
            return {j.id for j in self._jobs.values() if j.state in ("queued", "running")}

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def _run(self, job: Job, work: Work) -> None:
        try:
            job.check()
            job.state = "running"
            job.files = work(job)
            job.state = "completed"
            job.progress = 1
        except Cancelled:
            job.state = "cancelled"
        except Exception as e:  # anything the work raises fails the job, with its message for people
            job.state = "failed"
            job.error = str(e) or type(e).__name__
        finally:
            job.finished_at = time.monotonic()

    def _forget_old(self) -> None:
        now = time.monotonic()
        for job_id in [j.id for j in self._jobs.values() if j.finished_at and now - j.finished_at > self._keep]:
            del self._jobs[job_id]
