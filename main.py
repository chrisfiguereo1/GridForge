from contextlib import asynccontextmanager
import time
import uuid

from fastapi import FastAPI, HTTPException

import database
from database import get_job as load_job
from database import save_job
from models import Job, JobRequest
from resource_manager import ResourceManager
from scheduler import Scheduler
from worker import Worker
from observability import log_event

RESOURCE_MANAGER = ResourceManager()
WORKER = Worker(RESOURCE_MANAGER)
SCHEDULER = Scheduler(RESOURCE_MANAGER, on_scheduled=WORKER.submit)
WORKER.on_resources_available = SCHEDULER.schedule_queued_jobs


def recover_and_schedule() -> None:
    database.recover_interrupted_jobs()
    SCHEDULER.schedule_queued_jobs()


@asynccontextmanager
async def lifespan(_app):
    recover_and_schedule()
    yield


app = FastAPI(lifespan=lifespan)


@app.post("/jobs", status_code=201)
def submit_job(req: JobRequest) -> Job:
    job = Job(
        id=uuid.uuid4().hex[:12],
        gpu_type=req.gpu_type,
        gpus=req.gpus,
        priority=req.priority,
        sim=req.sim,
        created_at=time.time(),
    )
    save_job(job)
    log_event("job_submitted", "Job submitted", job_id=job.id)
    SCHEDULER.schedule_queued_jobs()
    return job


@app.get("/health")
def health() -> dict:
    database_healthy = database.check_health()
    if not database_healthy:
        raise HTTPException(status_code=503, detail="database unavailable")
    return {"status": "ok", "database": "ok"}


@app.get("/metrics")
def metrics() -> dict:
    return {
        "jobs": {"by_status": database.job_counts_by_status()},
        "gpus": {"utilization": RESOURCE_MANAGER.utilization()},
    }


@app.get("/jobs/{job_id}")
def get_job(job_id: str) -> Job:
    job = load_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    return job
