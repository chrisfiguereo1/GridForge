import threading
from typing import Callable, List, Optional

import database
from models import Job, Status, transition
from resource_manager import InsufficientResources, ResourceManager
from observability import log_event


class Scheduler:
    def __init__(
        self,
        resource_manager: Optional[ResourceManager] = None,
        on_scheduled: Optional[Callable[[Job, str], bool]] = None,
    ):
        self.resource_manager = resource_manager or ResourceManager()
        self.on_scheduled = on_scheduled
        self._schedule_lock = threading.RLock()

    def schedule_queued_jobs(self) -> List[Job]:
        with self._schedule_lock:
            return self._schedule_queued_jobs()

    def _schedule_queued_jobs(self) -> List[Job]:
        scheduled_jobs = []

        for job in database.list_queued_jobs():
            log_event("job_scheduling_started", "Attempting to schedule job", job_id=job.id)
            try:
                allocation_id = self.resource_manager.allocate_resources(
                    job.gpu_type, job.gpus, job_id=job.id
                )
            except (InsufficientResources, ValueError):
                log_event(
                    "job_scheduling_deferred",
                    "Job remains queued because resources are unavailable",
                    job_id=job.id,
                )
                continue

            try:
                transition(job, Status.SCHEDULED)
                database.save_job(job)
                log_event("job_scheduled", "Job scheduled", job_id=job.id)
            except Exception:
                self.resource_manager.release_resources(allocation_id, job_id=job.id)
                transition(job, Status.QUEUED)
                raise

            if self.on_scheduled is not None:
                try:
                    accepted = self.on_scheduled(job, allocation_id)
                except Exception:
                    self.resource_manager.release_resources(allocation_id, job_id=job.id)
                    transition(job, Status.QUEUED)
                    database.save_job(job)
                    raise
                if not accepted:
                    self.resource_manager.release_resources(allocation_id, job_id=job.id)
                    transition(job, Status.QUEUED)
                    database.save_job(job)
                    continue

            scheduled_jobs.append(job)

        return scheduled_jobs
