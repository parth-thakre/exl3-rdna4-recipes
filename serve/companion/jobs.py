"""Background jobs, their progress over SSE, and their logs."""

from __future__ import annotations

import collections
import json
import secrets
import threading
import time
from pathlib import Path
from typing import Any, Callable, Iterator

import tabby_telemetry

from . import ApiError
from .proc import redact
from .state import write_private

FINISHED = ("succeeded", "failed", "cancelled")
LOG_LINES = 500
KEEP_JOBS = 20
FIELDS = (
    "id", "kind", "target", "state", "phase", "message", "done_bytes", "total_bytes", "bytes_per_s", "eta_s",
    "error", "result", "created_at", "finished_at",
)


class Cancelled(Exception):
    pass


class JobFailed(Exception):
    def __init__(self, message: str, code: str = "failed", label: str | None = None, command: str | None = None) -> None:
        super().__init__(message)
        self.error = {"code": code, "message": message, "action": {"label": label, "command": command} if label else None}


class Job:
    """State changes go to subscribers as numbered events. The random ID is what lets EventSource read them."""

    def __init__(self, kind: str, target: str | None, secret_values: Callable[[], list[str]]) -> None:
        self.id = secrets.token_hex(16)
        self.kind, self.target = kind, target
        self.state, self.phase = "queued", "checking"
        self.message = "Waiting to start"
        self.done_bytes: int | None = None
        self.total_bytes: int | None = None
        self.bytes_per_s: int | None = None
        self.eta_s: int | None = None
        self.error: dict[str, Any] | None = None
        self.result: dict[str, Any] | None = None
        self.created_at = tabby_telemetry.utc_now_iso()
        self.finished_at: str | None = None
        self.cancel_event = threading.Event()
        self.log_path: Path | None = None
        self._secret_values = secret_values
        self._cond = threading.Condition()
        self._seq = 0
        self._events: collections.deque[tuple[int, str, dict[str, Any]]] = collections.deque(maxlen=LOG_LINES * 2)
        self._log: collections.deque[str] = collections.deque(maxlen=LOG_LINES)

    @property
    def finished(self) -> bool:
        return self.state in FINISHED

    @property
    def last_event_id(self) -> int:
        with self._cond:
            return self._seq

    def view(self) -> dict[str, Any]:
        with self._cond:
            return {name: getattr(self, name) for name in FIELDS}

    def lines(self) -> list[str]:
        with self._cond:
            return list(self._log)

    def _emit(self, event: str, data: dict[str, Any]) -> None:
        self._seq += 1
        self._events.append((self._seq, event, data))
        self._cond.notify_all()

    def update(self, **values: Any) -> None:
        with self._cond:
            if self.finished or all(getattr(self, k) == v for k, v in values.items()):
                return
            for key, value in values.items():
                setattr(self, key, value)
            self._emit("progress", self.view())

    def clean(self, text: str) -> str:
        """Without secrets, for anything that is shown or kept."""
        return redact(text, self._secret_values())

    def log(self, line: str) -> None:
        line = self.clean(line).rstrip()[:2000]
        if not line:
            return
        with self._cond:
            self._log.append(line)
            self._emit("log", {"line": line})
            if self.log_path is not None:
                try:
                    with open(self.log_path, "a", encoding="utf-8") as f:
                        f.write(line + "\n")
                except OSError:
                    self.log_path = None

    def finish(self, state: str, message: str, error: dict[str, Any] | None = None, result: dict[str, Any] | None = None) -> None:
        with self._cond:
            if self.finished:
                return
            self.state, self.message, self.error, self.result = state, message, error, result
            self.bytes_per_s = self.eta_s = None
            self.finished_at = tabby_telemetry.utc_now_iso()
            self._emit("done", self.view())

    def check_cancelled(self) -> None:
        if self.cancel_event.is_set():
            raise Cancelled

    def events(self, last_id: int | None, ping_s: float = 15.0) -> Iterator[tuple[int | None, str, dict[str, Any]] | None]:
        """
        A snapshot first, then what changes; None when there's been nothing to send for ping_s. A client that
        reconnects also gets the log lines it missed: the snapshot already covers the progress it missed.
        """
        with self._cond:
            missed = [e for e in self._events if last_id is not None and last_id < e[0] <= self._seq and e[1] == "log"]
            cursor = self._seq
            done = self.finished
            view = self.view()
        for event in missed:
            if event is missed[0]:
                yield (None, "snapshot", view)
            yield event
        if not missed:
            yield (cursor, "snapshot", view)
        if done:
            yield (cursor, "done", view)
            return
        while True:
            with self._cond:
                fresh = [e for e in self._events if e[0] > cursor]
                if not fresh:
                    self._cond.wait(ping_s)
                    fresh = [e for e in self._events if e[0] > cursor]
            if not fresh:
                yield None
                continue
            for event in fresh:
                cursor = event[0]
                yield event
                if event[1] == "done":
                    return


class Jobs:
    def __init__(self, folder: Path, secret_values: Callable[[], list[str]]) -> None:
        self.folder = folder
        self._secret_values = secret_values
        self._lock = threading.Lock()
        self._jobs: dict[str, Job] = {}
        self._history = self._load()

    def _load(self) -> list[dict[str, Any]]:
        """Finished jobs from earlier runs. One that was still running was cut off with the controller."""
        out = []
        for path in self.folder.glob("*.json"):
            try:
                view = json.loads(path.read_text(encoding="utf-8"))
                if view["id"] != path.stem:
                    continue
                if view["state"] not in FINISHED:
                    view.update(
                        state="failed", message="EXL3 Companion was closed while this was running",
                        error={"code": "interrupted", "message": "EXL3 Companion was closed while this was running", "action": None},
                        finished_at=view.get("finished_at") or tabby_telemetry.utc_now_iso(path.stat().st_mtime),
                    )
                    write_private(path, json.dumps(view))
                out.append({name: view.get(name) for name in FIELDS})
            except (OSError, ValueError, KeyError, TypeError):
                continue
        return sorted(out, key=lambda v: v["created_at"] or "", reverse=True)

    def _save(self, job: Job) -> None:
        try:
            write_private(self.folder / f"{job.id}.json", json.dumps(job.view()))
        except OSError:
            pass

    def _prune_locked(self) -> None:
        finished = sorted((j for j in self._jobs.values() if j.finished), key=lambda j: j.created_at, reverse=True)
        for job in finished[KEEP_JOBS:]:
            del self._jobs[job.id]
        keep = {j.id for j in self._jobs.values()}
        self._history = self._history[: max(0, KEEP_JOBS - 1 - len(keep))]  # 1: the job that is about to start
        keep |= {v["id"] for v in self._history}
        for path in self.folder.iterdir():
            if path.suffix in (".json", ".log") and path.stem not in keep:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    continue  # an old log is no reason not to start

    def active(self, kinds: tuple[str, ...]) -> Job | None:
        with self._lock:
            return next((j for j in self._jobs.values() if j.kind in kinds and not j.finished), None)

    def start(
        self, kind: str, target: str | None, work: Callable[[Job], dict[str, Any] | None],
        exclusive: tuple[str, ...], done_message: str,
    ) -> Job:
        """Run work(job) in a thread, unless a job of one of the exclusive kinds is still running."""
        job = Job(kind, target, self._secret_values)
        with self._lock:
            other = next((j for j in self._jobs.values() if j.kind in exclusive and not j.finished), None)
            if other is not None:
                raise ApiError("busy", "Another task is still running. Wait for it or cancel it first.", job_id=other.id)
            # All that can fail, as on a full disk, comes before the job counts as running: nothing would ever finish it
            self.folder.mkdir(mode=0o700, exist_ok=True)
            self._prune_locked()
            job.log_path = self.folder / f"{job.id}.log"
            job.log_path.touch(mode=0o600)
            self._jobs[job.id] = job
        self._save(job)

        def main() -> None:
            job.update(state="running")
            try:
                result = work(job)
                job.check_cancelled()
                job.finish("succeeded", done_message, result=result)
            except Cancelled:
                job.finish("cancelled", "Cancelled")
            except JobFailed as exc:
                if job.cancel_event.is_set():
                    job.finish("cancelled", "Cancelled")
                else:
                    job.finish("failed", str(exc), error=exc.error)
            except Exception as exc:
                job.log(f"{type(exc).__name__}: {exc}")
                message = redact(str(exc), self._secret_values())
                job.finish("failed", "Something went wrong", error={"code": "internal", "message": message, "action": None})
            finally:
                job.finish("failed", "Something went wrong")  # only if none of the above could
                self._save(job)

        try:
            threading.Thread(target=main, name=f"job-{kind}", daemon=True).start()
        except RuntimeError:  # no more threads
            job.finish("failed", "Something went wrong")
            self._save(job)
            raise
        return job

    def find(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def require_view(self, job_id: str) -> dict[str, Any]:
        job = self.find(job_id)
        if job is not None:
            return job.view()
        with self._lock:
            old = next((v for v in self._history if v["id"] == job_id), None)
        if old is None:
            raise ApiError("not_found", "No such task")
        return old

    def lines(self, job_id: str) -> list[str]:
        job = self.find(job_id)
        if job is not None:
            return job.lines()
        self.require_view(job_id)  # only names we know become a path
        try:
            text = (self.folder / f"{job_id}.log").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return []
        return text.splitlines()[-LOG_LINES:]

    def list(self) -> list[dict[str, Any]]:
        with self._lock:
            views = [*(j.view() for j in self._jobs.values()), *self._history]
        views.sort(key=lambda v: v["created_at"] or "", reverse=True)
        active = [v for v in views if v["state"] not in FINISHED]
        return active + [v for v in views if v["state"] in FINISHED][:KEEP_JOBS]

    def cancel(self, job_id: str) -> dict[str, Any]:
        job = self.find(job_id)
        if job is None or job.finished:
            self.require_view(job_id)
            raise ApiError("conflict", "That task has already finished")
        job.cancel_event.set()
        job.update(message="Cancelling")
        return job.view()

    def stop_all(self, timeout: float = 15.0) -> None:
        """On shutdown. A download keeps its files and resumes next time."""
        with self._lock:
            running = [j for j in self._jobs.values() if not j.finished]
        for job in running:
            job.cancel_event.set()
        deadline = time.monotonic() + timeout
        while any(not j.finished for j in running) and time.monotonic() < deadline:
            time.sleep(0.05)
