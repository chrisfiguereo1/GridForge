# GridForge

GridForge is a small GPU job scheduling and monitoring service. It accepts job requests, persists job state in SQLite, reserves capacity from a configured in-process GPU inventory, and executes simulated jobs through a background worker. A React/Vite dashboard provides an operator view of health, capacity, the queue, and recent jobs.

GridForge is currently a development and integration reference service. The worker does not launch CUDA, container, or user workloads: execution is simulated with a sleep duration and an optional forced failure.

## Technology choices

- **Python 3.11, FastAPI, and Uvicorn** — a compact typed HTTP API with a simple local development server.
- **SQLite** — zero-configuration persistence suitable for local development and the current single-process architecture.
- **Python `threading`** — lightweight background execution for the simulated worker and resource-release callbacks.
- **React, TypeScript, and Vite** — a small, type-checked dashboard with fast local development and a straightforward production build.
- **Plain CSS** — the dashboard uses a focused dark infrastructure visual system without adding a component or charting library.
- **GitHub Actions** — runs the Python test suite and builds the backend Docker image after tests pass.

## System architecture

```mermaid
flowchart LR
    Browser[React / Vite dashboard] -->|REST + CORS| API[FastAPI API]
    API --> DB[(SQLite jobs database)]
    API --> Scheduler[Priority scheduler]
    Scheduler --> RM[In-process resource manager]
    Scheduler --> Worker[Background worker thread]
    Worker -->|simulated duration / failure| Job[Simulated job execution]
    Worker -->|release resources and reschedule| RM
    Worker --> DB
    API --> Metrics[Health and metrics endpoints]
    Metrics --> DB
    Metrics --> RM
```

The dashboard is a separate Vite development server. The Docker image and Compose service currently package and run the backend API only.

## Job lifecycle and scheduling

1. `POST /jobs` validates the request, creates a `queued` job, and persists it.
2. The scheduler reads queued jobs in descending priority order, using creation time as the tie-breaker.
3. The resource manager reserves the requested GPU type and count. `gpu_type: "any"` selects the first configured pool with enough available GPUs.
4. The job becomes `scheduled`, is accepted by the worker, and transitions to `running`.
5. The worker sleeps for the requested simulation duration. A request with `sim.fail: true` raises a simulated error.
6. Successful jobs become `succeeded`. Failed jobs are retried up to three total attempts when the rescheduler is configured; the final result becomes `failed`.
7. Every completed attempt releases its allocation. Released capacity triggers another scheduling pass for queued jobs.
8. On startup, persisted `scheduled` and `running` jobs are reset to `queued` and scheduled again. Allocations themselves are process-local and are rebuilt by scheduling.

Supported statuses are `queued`, `scheduled`, `running`, `succeeded`, and `failed`.

## Local development

### Backend

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
uvicorn main:app --reload --port 8000
```

The API uses `gridforge.db` by default. Set `GRIDFORGE_DB_PATH` to use another SQLite file. The default dashboard origins are `http://localhost:5173` and `http://127.0.0.1:5173`; override them with a comma-separated `GRIDFORGE_CORS_ORIGINS` value.

### Dashboard

In a second terminal:

```bash
npm install
npm run dev
```

The dashboard is available at <http://localhost:5173>. It calls `http://localhost:8000` by default. To point it elsewhere:

```bash
VITE_API_URL=http://localhost:8000 npm run dev
```

Create a production frontend bundle with `npm run build`; preview it with `npm run preview`.

## Docker

The included image runs the backend on port 8000 and persists the database in `/data`:

```bash
docker compose up --build
```

The API is then available at <http://localhost:8000>. The dashboard is not copied into the backend image, so run the Vite dashboard separately for the current local setup. The service is intentionally configured as one replica because GPU allocations and worker state are held in process memory.

## API

All request and response bodies are JSON.

| Method | Endpoint | Description |
| --- | --- | --- |
| `POST` | `/jobs` | Submit a job. Returns `201` with the created job. Unsupported GPU types return `422`. |
| `GET` | `/jobs` | Return the 100 most recently created jobs. |
| `GET` | `/jobs/{job_id}` | Return one job, or `404` if it does not exist. |
| `GET` | `/health` | Check that the jobs table is available. Returns `503` when unavailable. |
| `GET` | `/metrics` | Return job counts by status and per-GPU capacity/allocation/availability. |

Submit a simulated job:

```bash
curl -X POST http://localhost:8000/jobs \
  -H 'Content-Type: application/json' \
  -d '{
    "gpu_type": "any",
    "gpus": 1,
    "priority": 10,
    "sim": {"duration_seconds": 15}
  }'
```

Submit a simulated failure:

```bash
curl -X POST http://localhost:8000/jobs \
  -H 'Content-Type: application/json' \
  -d '{
    "gpu_type": "a100",
    "gpus": 1,
    "sim": {"fail": true, "error": "validation failure"}
  }'
```

Inspect the queue and metrics:

```bash
curl http://localhost:8000/jobs
curl http://localhost:8000/metrics
curl http://localhost:8000/health
```

`gpus` must be between 1 and 8. Priority must be between -100 and 100. The default inventory is 8 `a100` GPUs and 4 `h100` GPUs; this is a software inventory, not a probe of host hardware.

## Testing and CI

Run the complete Python suite with isolated temporary databases:

```bash
python -m unittest discover \
  --start-directory tests \
  --pattern 'test_*.py' \
  --verbose
```

Build the dashboard:

```bash
npm run build
```

GitHub Actions runs on pushes and pull requests targeting `main`. The `tests` job installs the pinned Python dependencies and runs the full `unittest` discovery suite. The Docker build job depends on that job and runs only after it succeeds. The current CI workflow does not yet run the frontend build or publish/deploy an image.

## Known limitations and future production work

- GPU execution is simulated; no CUDA work, GPU discovery, isolation, quotas, or workload containers are implemented.
- Resource allocations, active worker threads, and scheduler state are process-local. Horizontal scaling or multiple API workers can produce incorrect capacity views.
- SQLite is appropriate for this local design but is not a distributed job queue or production concurrency store.
- There is no authentication, authorization, tenant isolation, rate limiting, cancellation, job logs, pagination, or streaming status API.
- Retry policy is fixed at three total attempts and uses the same simulation payload; there is no backoff policy or dead-letter queue.
- Metrics are application snapshots, not Prometheus/OpenTelemetry metrics, and health checks only validate SQLite table availability.
- The dashboard is currently developed and served separately from the backend container.

Production improvements would include a durable queue and transactional scheduler, external resource accounting, real workload execution isolation, a production database, authentication and authorization, structured metrics/traces, API pagination and cancellation, frontend CI coverage, and a deliberate deployment strategy.
