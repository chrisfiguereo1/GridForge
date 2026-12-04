
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field


class Status(str, Enum):
    QUEUED = "queued"
    SCHEDULED = "scheduled"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class JobRequest(BaseModel):
    gpu_type: str = "any"
    gpus: int = Field(1, ge=1, le=8)
    priority: int = Field(0, ge=-100, le=100)
    sim: dict = {}


class Job(BaseModel):
    id: str
    status: Status = Status.QUEUED
    gpu_type: str
    gpus: int
    priority: int
    sim: dict
    created_at: float
    error: Optional[str] = None
    attempts: int = 0


ALLOWED = {
    Status.QUEUED:    {Status.SCHEDULED},
    Status.SCHEDULED: {Status.RUNNING, Status.QUEUED},
    Status.RUNNING:   {Status.SUCCEEDED, Status.FAILED, Status.QUEUED},
    Status.SUCCEEDED: set(),
    Status.FAILED:    set(),
}


def transition(job: Job, new_status: Status) -> None:
    if new_status not in ALLOWED[job.status]:
        raise ValueError(f"cannot go from {job.status.value} to {new_status.value}")
    job.status = new_status

