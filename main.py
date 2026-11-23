import time
import uuid

from fastapi import FastAPI, HTTPException

from models import Job, JobRequest

app = FastAPI()

JOBS: dict[str, Job] = {}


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
    JOBS[job.id] = job
    return job


@app.get("/jobs/{job_id}")
def get_job(job_id: str) -> Job:
    job = JOBS.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    return job