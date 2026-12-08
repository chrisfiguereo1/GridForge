from contextlib import asynccontextmanager
import os
import math
import time
import uuid

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

import database
from database import get_job as load_job
from database import save_job
from models import Job, JobRequest
from resource_manager import ANY_GPU_TYPE, ResourceManager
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
    database.init_db()
    recover_and_schedule()
    yield


app = FastAPI(lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        origin.strip()
        for origin in os.getenv(
            "GRIDFORGE_CORS_ORIGINS",
            "http://localhost:5173,http://127.0.0.1:5173",
        ).split(",")
        if origin.strip()
    ],
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


@app.post("/jobs", status_code=201)
def submit_job(req: JobRequest) -> Job:
    if req.gpu_type != ANY_GPU_TYPE and req.gpu_type not in RESOURCE_MANAGER.utilization():
        raise HTTPException(status_code=422, detail=f"unsupported GPU type: {req.gpu_type}")

    duration_value = req.sim.get("duration_seconds", req.sim.get("seconds", 0))
    try:
        duration = float(duration_value)
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail="simulation duration must be numeric")
    if not math.isfinite(duration) or duration < 0:
        raise HTTPException(status_code=422, detail="simulation duration must be finite and non-negative")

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


@app.get("/jobs", response_model=list[Job])
def list_jobs() -> list[Job]:
    return database.list_jobs()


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
