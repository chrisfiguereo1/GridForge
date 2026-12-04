from typing import Callable, List, Optional

import database
from models import Job, Status, transition
from resource_manager import InsufficientResources, ResourceManager


class Scheduler:
    def __init__(
        self,
        resource_manager: Optional[ResourceManager] = None,
        on_scheduled: Optional[Callable[[Job, str], bool]] = None,
    ):
        self.resource_manager = resource_manager or ResourceManager()
        self.on_scheduled = on_scheduled

    def schedule_queued_jobs(self) -> List[Job]:
        scheduled_jobs = []

        for job in database.list_queued_jobs():
            try:
                allocation_id = self.resource_manager.allocate_resources(
                    job.gpu_type, job.gpus
                )
            except (InsufficientResources, ValueError):
                continue

            try:
                transition(job, Status.SCHEDULED)
                database.save_job(job)
            except Exception:
                self.resource_manager.release_resources(allocation_id)
                transition(job, Status.QUEUED)
                raise

            if self.on_scheduled is not None:
                try:
                    accepted = self.on_scheduled(job, allocation_id)
                except Exception:
                    self.resource_manager.release_resources(allocation_id)
                    transition(job, Status.QUEUED)
                    database.save_job(job)
                    raise
                if not accepted:
                    self.resource_manager.release_resources(allocation_id)
                    transition(job, Status.QUEUED)
                    database.save_job(job)
                    continue

            scheduled_jobs.append(job)

        return scheduled_jobs
