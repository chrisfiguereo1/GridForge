#!/usr/bin/env python3
"""HTTP reliability checks for a running GridForge API.

Usage:
    python3 scripts/http_reliability_test.py --base-url http://127.0.0.1:18000

The harness uses only the Python standard library so it can run in CI or from a
clean test environment. It never writes to the repository database; point the
server at a temporary GRIDFORGE_DB_PATH before starting it.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from http.client import HTTPResponse
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


TERMINAL = {"succeeded", "failed"}


@dataclass
class Response:
    status: int
    body: Any
    elapsed_ms: float


def request(base_url: str, method: str, path: str, payload: Any = None) -> Response:
    data = None if payload is None else json.dumps(payload).encode()
    headers = {"Content-Type": "application/json"} if data is not None else {}
    started = time.perf_counter()
    try:
        with urlopen(
            Request(base_url.rstrip("/") + path, data=data, headers=headers, method=method),
            timeout=10,
        ) as response:
            return Response(response.status, json.load(response), (time.perf_counter() - started) * 1000)
    except HTTPError as error:
        try:
            body = json.load(error)
        except Exception:
            body = error.read().decode(errors="replace")
        return Response(error.code, body, (time.perf_counter() - started) * 1000)


def expect(response: Response, status: int, label: str) -> None:
    if response.status != status:
        raise AssertionError(f"{label}: expected HTTP {status}, got {response.status}: {response.body}")


def wait_for_terminal(base_url: str, job_id: str, timeout: float = 20) -> tuple[dict, float]:
    started = time.perf_counter()
    deadline = started + timeout
    while time.perf_counter() < deadline:
        response = request(base_url, "GET", f"/jobs/{job_id}")
        expect(response, 200, f"poll {job_id}")
        if response.body["status"] in TERMINAL:
            return response.body, (time.perf_counter() - started) * 1000
        time.sleep(0.02)
    raise AssertionError(f"job {job_id} did not reach terminal status within {timeout}s")


def run(base_url: str, count: int) -> dict[str, Any]:
    started = time.perf_counter()

    checks = {}
    health = request(base_url, "GET", "/health")
    expect(health, 200, "health")
    checks["health"] = health.body

    metrics = request(base_url, "GET", "/metrics")
    expect(metrics, 200, "initial metrics")
    initial_capacity = {
        key: value["capacity"] for key, value in metrics.body["gpus"]["utilization"].items()
    }

    for payload, label in [
        ({"gpu_type": "t4"}, "unsupported GPU"),
        ({"gpus": 0}, "zero GPUs"),
        ({"gpus": 9}, "too many GPUs"),
        ({"priority": 101}, "high priority"),
        ({"sim": {"duration_seconds": "not-a-number"}}, "invalid simulation duration"),
    ]:
        response = request(base_url, "POST", "/jobs", payload)
        expect(response, 422, label)
    checks["validation"] = "all expected 422 responses"

    retry = request(
        base_url,
        "POST",
        "/jobs",
        {"gpu_type": "a100", "gpus": 1, "sim": {"fail": True, "error": "http retry"}},
    )
    expect(retry, 201, "retry job submission")
    retry_job, retry_latency = wait_for_terminal(base_url, retry.body["id"])
    if retry_job["status"] != "failed" or retry_job["attempts"] != 3:
        raise AssertionError(f"retry behavior mismatch: {retry_job}")
    checks["retry"] = {"status": retry_job["status"], "attempts": retry_job["attempts"], "terminal_ms": retry_latency}

    payloads = []
    for index in range(count):
        gpu_type = ["any", "a100", "h100"][index % 3]
        gpus = (index % 3) + 1
        sim: dict[str, Any] = {"duration_seconds": 0.01 + (index % 5) * 0.005}
        if index % 17 == 0:
            sim.update(fail=True, error=f"stress failure {index}")
        payloads.append(
            {
                "gpu_type": gpu_type,
                "gpus": gpus,
                "priority": (index % 11) - 5,
                "sim": sim,
            }
        )

    submit_started = time.perf_counter()
    submitted: list[tuple[str, float]] = []
    submission_errors: list[str] = []
    with ThreadPoolExecutor(max_workers=min(count, 32)) as executor:
        futures = [executor.submit(request, base_url, "POST", "/jobs", payload) for payload in payloads]
        for future in as_completed(futures):
            response = future.result()
            if response.status != 201:
                submission_errors.append(f"HTTP {response.status}: {response.body}")
            else:
                submitted.append((response.body["id"], response.elapsed_ms))

    if submission_errors:
        raise AssertionError(f"stress submissions failed: {submission_errors[:3]}")

    max_allocated = {key: 0 for key in initial_capacity}
    metric_samples = 0
    terminal_times: list[float] = []
    terminal_statuses: dict[str, int] = {"succeeded": 0, "failed": 0}
    remaining = {job_id for job_id, _ in submitted}
    deadline = time.perf_counter() + 60
    while remaining and time.perf_counter() < deadline:
        metrics = request(base_url, "GET", "/metrics")
        expect(metrics, 200, "stress metrics")
        metric_samples += 1
        for gpu_type, usage in metrics.body["gpus"]["utilization"].items():
            max_allocated[gpu_type] = max(max_allocated.get(gpu_type, 0), usage["allocated"])
            if usage["allocated"] < 0 or usage["allocated"] > usage["capacity"]:
                raise AssertionError(f"GPU over-allocation observed: {gpu_type}: {usage}")
        for job_id in list(remaining):
            response = request(base_url, "GET", f"/jobs/{job_id}")
            expect(response, 200, f"stress job {job_id}")
            if response.body["status"] in TERMINAL:
                remaining.remove(job_id)
                terminal_times.append(response.elapsed_ms)
                terminal_statuses[response.body["status"]] += 1
        time.sleep(0.02)
    if remaining:
        raise AssertionError(f"jobs remained non-terminal: {len(remaining)}")

    final_metrics = request(base_url, "GET", "/metrics")
    expect(final_metrics, 200, "final metrics")
    final_utilization = final_metrics.body["gpus"]["utilization"]
    for gpu_type, capacity in initial_capacity.items():
        usage = final_utilization[gpu_type]
        if usage["allocated"] != 0 or usage["available"] != capacity:
            raise AssertionError(f"GPU resources not fully released: {gpu_type}: {usage}")

    jobs = request(base_url, "GET", "/jobs")
    expect(jobs, 200, "list jobs")
    missing = request(base_url, "GET", "/jobs/does-not-exist")
    expect(missing, 404, "missing job")

    elapsed_ms = (time.perf_counter() - started) * 1000
    submission_ms = [latency for _, latency in submitted]
    return {
        "count": count,
        "total_elapsed_ms": round(elapsed_ms, 2),
        "throughput_jobs_per_second": round(count / (elapsed_ms / 1000), 2),
        "submission_response_ms": {
            "min": round(min(submission_ms), 2),
            "median": round(statistics.median(submission_ms), 2),
            "max": round(max(submission_ms), 2),
        },
        "terminal_statuses": terminal_statuses,
        "terminal_poll_response_ms": {
            "median": round(statistics.median(terminal_times), 2),
            "max": round(max(terminal_times), 2),
        },
        "metric_samples": metric_samples,
        "max_allocated_by_gpu": max_allocated,
        "capacity_by_gpu": initial_capacity,
        "final_utilization": final_utilization,
        "checks": checks,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--count", type=int, default=100)
    args = parser.parse_args()
    try:
        print(json.dumps(run(args.base_url, args.count), indent=2, sort_keys=True))
    except (AssertionError, OSError, URLError) as error:
        print(f"HTTP reliability test failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
