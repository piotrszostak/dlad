"""Queue, scheduler, archive, resume, album finalization (T13)."""

from __future__ import annotations

from app.models import JobSpec

BRAKE_SECONDS = 600
LOG_RETENTION_DAYS = 30
METADATA_WAIT_S = 60.0


class JobManager:
    async def start(self) -> None:
        """Resume interrupted jobs, clean logs/orphans, start the scheduler."""
        raise NotImplementedError

    async def stop(self) -> None:
        raise NotImplementedError

    async def submit(self, spec: JobSpec) -> str:
        raise NotImplementedError

    async def cancel(self, job_id: str) -> None:
        raise NotImplementedError

    async def retry(self, job_id: str) -> None:
        raise NotImplementedError

    async def retry_failed(self) -> int:
        raise NotImplementedError

    def clear(self, state: str) -> int:
        """Delete finished jobs with state "done" or "error" (archive stays)."""
        raise NotImplementedError

    def list_jobs(
        self,
        *,
        state: str | None = None,
        q: str | None = None,
        cursor: str | None = None,
        limit: int = 50,
    ) -> dict:
        """{"items": [job dict], "next_cursor": str|None}"""
        raise NotImplementedError

    def get_job(self, job_id: str) -> dict | None:
        raise NotImplementedError

    def job_log(self, job_id: str) -> str:
        raise NotImplementedError

    async def start_queue(self) -> None:
        raise NotImplementedError

    def set_autostart(self, enabled: bool) -> None:
        raise NotImplementedError

    async def resume(self) -> None:
        """Release the brake."""
        raise NotImplementedError

    def status(self) -> dict:
        """{"autostart", "active", "brake": {"reason", "until"}|None}"""
        raise NotImplementedError


_manager: JobManager | None = None


def get_manager() -> JobManager:
    global _manager
    if _manager is None:
        _manager = JobManager()
    return _manager


def set_manager(manager: JobManager | None) -> None:
    global _manager
    _manager = manager


# == T19: chapters ==
