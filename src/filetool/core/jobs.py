"""오래 걸리는 작업을 뒤에서 돌린다. GUI와 MCP가 함께 쓴다."""

from __future__ import annotations

import itertools
import logging
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from .errors import Cancelled, FtError
from .registry import load_all
from .runner import Report, run


@dataclass
class Job:
    id: str
    title: str
    operation: str
    state: str = "waiting"  # waiting → running → done / failed / cancelled
    progress: float = 0.0
    message: str = ""
    report: Report | None = None
    error: str | None = None
    created: float = field(default_factory=time.time)
    cancel: threading.Event = field(default_factory=threading.Event)
    finished: threading.Event = field(default_factory=threading.Event)

    def to_json(self) -> dict:
        result = {
            "id": self.id, "title": self.title, "operation": self.operation, "state": self.state,
            "progress": round(self.progress, 3), "message": self.message,
        }
        if self.error:
            result["error"] = self.error
        if self.report:
            result["report"] = self.report.to_json()
        return result


class JobManager:
    def __init__(self, workers: int = 3, keep: int = 100) -> None:
        self._pool = ThreadPoolExecutor(workers, thread_name_prefix="job")
        self._jobs: dict[str, Job] = {}
        self._ids = itertools.count(1)
        self._keep = keep
        self._lock = threading.Lock()

    def submit(self, op_id: str, inputs: list[str], params: dict, listener: Callable[[Job], None] | None = None, **kw) -> Job:
        op = load_all().get(op_id)
        with self._lock:
            job = Job(str(next(self._ids)), op.title, op_id)
            self._jobs[job.id] = job
            done = [j.id for j in self._jobs.values() if j.finished.is_set()]
            for old in done[: max(0, len(self._jobs) - self._keep)]:
                del self._jobs[old]

        def progress(fraction: float, message: str) -> None:
            job.progress, job.message = fraction, message
            if listener:
                listener(job)

        def work() -> None:
            try:
                if job.cancel.is_set():
                    raise Cancelled
                job.state = "running"
                job.report = run(op_id, inputs, params, cancel=job.cancel, on_progress=progress, **kw)
                job.state = "done" if job.report.ok else "failed"
            except Cancelled:
                job.state = "cancelled"
            except FtError as e:
                job.state, job.error = "failed", str(e)
            except Exception as e:
                logging.getLogger("filetool").exception("%s 실패", op_id)
                job.state, job.error = "failed", f"처리하지 못했습니다: {type(e).__name__}: {e}"
            finally:
                job.finished.set()

        self._pool.submit(work)
        return job

    def get(self, job_id: str) -> Job:
        try:
            return self._jobs[job_id]
        except KeyError:
            raise FtError(f"없는 작업입니다: {job_id}") from None

    def all(self) -> list[Job]:
        return list(self._jobs.values())

    def shutdown(self) -> None:
        for job in self.all():
            job.cancel.set()
        self._pool.shutdown(wait=True, cancel_futures=True)
