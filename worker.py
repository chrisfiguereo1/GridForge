import threading
import time
from typing import Callable, Dict, Optional

import database
from models import Job, Status, transition
from resource_manager import ResourceManager
from observability import log_event


MAX_ATTEMPTS = 3
RETRY_DELAY_SECONDS = 0.05


class Worker:
    def __init__(
        self,
        resource_manager: ResourceManager,
        on_resources_available: Optional[Callable[[], None]] = None,
        retry_delay: float = RETRY_DELAY_SECONDS,
    ):
        self.resource_manager = resource_manager
        self.on_resources_available = on_resources_available
        self.retry_delay = retry_delay
        self._active_jobs = set()
        self._completed_events: Dict[str, threading.Event] = {}
        self._lock = threading.Lock()

    def submit(self, job: Job, allocation_id: str) -> bool:
        with self._lock:
            if job.status != Status.SCHEDULED or job.id in self._active_jobs:
                return False

            self._active_jobs.add(job.id)
            self._completed_events[job.id] = threading.Event()

        log_event("job_execution_accepted", "Job accepted by worker", job_id=job.id)

        thread = threading.Thread(
            target=self._run_job,
            args=(job, allocation_id),
            name=f"gridforge-worker-{job.id}",
            daemon=True,
        )
        thread.start()
        return True

    def wait_for_job(self, job_id: str, timeout: Optional[float] = None) -> bool:
        with self._lock:
            event = self._completed_events.get(job_id)
        return event is not None and event.wait(timeout)

    def _run_job(self, job: Job, allocation_id: str) -> None:
        should_retry = False
        try:
            try:
                transition(job, Status.RUNNING)
                job.attempts += 1
                job.error = None
                database.save_job(job)
                log_event(
                    "job_execution_started",
                    "Job execution started",
                    job_id=job.id,
                    attempt=job.attempts,
                )
                self._simulate_execution(job)
                transition(job, Status.SUCCEEDED)
                database.save_job(job)
                log_event("job_succeeded", "Job execution succeeded", job_id=job.id)
            except Exception as error:
                job.error = str(error)
                should_retry = (
                    job.attempts < MAX_ATTEMPTS
                    and self.on_resources_available is not None
                )
                if should_retry:
                    transition(job, Status.QUEUED)
                    log_event(
                        "job_retry_scheduled",
                        "Job failed and will be retried",
                        job_id=job.id,
                        attempt=job.attempts,
                        error=str(error),
                    )
                elif job.status in {Status.SCHEDULED, Status.RUNNING}:
                    transition(job, Status.FAILED)
                    log_event(
                        "job_failed",
                        "Job execution failed",
                        job_id=job.id,
                        attempt=job.attempts,
                        error=str(error),
                    )
                try:
                    database.save_job(job)
                except Exception:
                    pass
        finally:
            self.resource_manager.release_resources(allocation_id, job_id=job.id)
            self._finish_attempt(job.id, retry=should_retry)

        if should_retry:
            time.sleep(self.retry_delay)
        self._reschedule_queued_jobs()

    def _finish_attempt(self, job_id: str, retry: bool) -> None:
        with self._lock:
            self._active_jobs.discard(job_id)
            if not retry:
                self._completed_events[job_id].set()

    def _reschedule_queued_jobs(self) -> None:
        if self.on_resources_available is not None:
            try:
                self.on_resources_available()
            except Exception:
                pass

    @staticmethod
    def _simulate_execution(job: Job) -> None:
        duration = job.sim.get("duration_seconds", job.sim.get("seconds", 0))
        time.sleep(float(duration))
        if job.sim.get("fail"):
            raise RuntimeError(job.sim.get("error", "simulated job failure"))
