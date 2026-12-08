import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

import database
import main
from models import Job, JobRequest, Status
from resource_manager import ResourceManager
from scheduler import Scheduler
from worker import Worker


class GridForgeIntegrationTests(unittest.TestCase):
    """End-to-end coverage using the public API functions and real worker threads."""

    def setUp(self):
        self.temp_directory = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_directory.name) / "gridforge.db"
        self.database_path_patch = patch.object(
            database, "database_path", return_value=self.db_path
        )
        self.database_path_patch.start()
        database.init_db()

        self.original_runtime = (main.RESOURCE_MANAGER, main.WORKER, main.SCHEDULER)
        self.manager = ResourceManager({"a100": 1, "h100": 1})
        self.worker = Worker(self.manager, retry_delay=0.001)
        self.scheduler = Scheduler(self.manager, on_scheduled=self.worker.submit)
        self.worker.on_resources_available = self.scheduler.schedule_queued_jobs
        main.RESOURCE_MANAGER = self.manager
        main.WORKER = self.worker
        main.SCHEDULER = self.scheduler

    def tearDown(self):
        main.RESOURCE_MANAGER, main.WORKER, main.SCHEDULER = self.original_runtime
        self.database_path_patch.stop()
        self.temp_directory.cleanup()

    def wait_for_status(self, job_id, expected, timeout=2):
        deadline = time.time() + timeout
        while time.time() < deadline:
            job = database.get_job(job_id)
            if job is not None and job.status == expected:
                return job
            time.sleep(0.005)
        self.fail(f"job {job_id} did not reach {expected.value}")

    def wait_for_terminal(self, job_id, timeout=2):
        deadline = time.time() + timeout
        while time.time() < deadline:
            job = database.get_job(job_id)
            if job is not None and job.status in {Status.SUCCEEDED, Status.FAILED}:
                remaining = max(0, deadline - time.time())
                self.assertTrue(self.worker.wait_for_job(job_id, timeout=remaining))
                return database.get_job(job_id)
            time.sleep(0.005)
        self.fail(f"job {job_id} did not reach a terminal state")

    def test_api_submission_runs_to_completion_and_cleans_up_resources(self):
        job = main.submit_job(
            JobRequest(gpu_type="a100", sim={"duration_seconds": 0.02})
        )

        completed = self.wait_for_terminal(job.id)

        self.assertEqual(completed.status, Status.SUCCEEDED)
        self.assertEqual(completed.attempts, 1)
        self.assertEqual(self.manager.utilization()["a100"]["allocated"], 0)

    def test_concurrent_submissions_contend_for_gpu_and_all_complete(self):
        start = threading.Barrier(4)

        def submit():
            start.wait()
            return main.submit_job(
                JobRequest(gpu_type="a100", sim={"duration_seconds": 0.1})
            )

        with ThreadPoolExecutor(max_workers=3) as executor:
            futures = [executor.submit(submit) for _ in range(3)]
            start.wait()
            jobs = [future.result() for future in futures]

        completed = [self.wait_for_terminal(job.id) for job in jobs]

        self.assertTrue(all(job.status == Status.SUCCEEDED for job in completed))
        self.assertTrue(all(job.attempts == 1 for job in completed))
        self.assertEqual(self.manager.utilization()["a100"]["allocated"], 0)

    def test_failed_job_retries_three_times_and_releases_resources(self):
        job = main.submit_job(
            JobRequest(
                gpu_type="a100",
                sim={"fail": True, "error": "integration failure"},
            )
        )

        failed = self.wait_for_terminal(job.id)

        self.assertEqual(failed.status, Status.FAILED)
        self.assertEqual(failed.attempts, 3)
        self.assertEqual(failed.error, "integration failure")
        self.assertEqual(self.manager.utilization()["a100"]["allocated"], 0)

    def test_restart_recovery_requeues_interrupted_jobs(self):
        for job_id, status in (("scheduled-job", Status.SCHEDULED), ("running-job", Status.RUNNING)):
            database.save_job(
                Job(
                    id=job_id,
                    status=status,
                    gpu_type="a100",
                    gpus=1,
                    priority=0,
                    sim={},
                    created_at=time.time(),
                    attempts=1,
                )
            )

        main.recover_and_schedule()

        recovered = [
            self.wait_for_terminal("scheduled-job"),
            self.wait_for_terminal("running-job"),
        ]

        self.assertTrue(all(job.status == Status.SUCCEEDED for job in recovered))
        self.assertTrue(all(job.attempts == 2 for job in recovered))
        self.assertEqual(self.manager.utilization()["a100"]["allocated"], 0)

    def test_priority_scheduler_runs_high_priority_job_first(self):
        low = Job(
            id="low-priority",
            gpu_type="a100",
            gpus=1,
            priority=1,
            sim={"duration_seconds": 0.1},
            created_at=1,
        )
        high = Job(
            id="high-priority",
            gpu_type="a100",
            gpus=1,
            priority=10,
            sim={"duration_seconds": 0.1},
            created_at=2,
        )
        database.save_job(low)
        database.save_job(high)

        self.scheduler.schedule_queued_jobs()

        self.assertIn(
            database.get_job("high-priority").status,
            {Status.SCHEDULED, Status.RUNNING},
        )
        self.assertEqual(database.get_job("low-priority").status, Status.QUEUED)
        self.assertEqual(self.wait_for_terminal("high-priority").status, Status.SUCCEEDED)
        self.assertEqual(self.wait_for_terminal("low-priority").status, Status.SUCCEEDED)

    def test_any_gpu_type_uses_available_gpu_and_unsupported_type_is_rejected(self):
        job = main.submit_job(JobRequest(gpu_type="any", sim={"duration_seconds": 0.1}))
        self.wait_for_status(job.id, Status.RUNNING)
        self.assertEqual(self.manager.utilization()["a100"]["allocated"], 1)
        self.assertEqual(self.wait_for_terminal(job.id).status, Status.SUCCEEDED)

        with self.assertRaises(HTTPException) as context:
            main.submit_job(JobRequest(gpu_type="t4"))
        self.assertEqual(context.exception.status_code, 422)
        self.assertEqual(database.job_counts_by_status()["queued"], 0)

    def test_invalid_simulation_duration_is_rejected(self):
        for sim in (
            {"duration_seconds": "not-a-number"},
            {"duration_seconds": -1},
            {"duration_seconds": float("inf")},
        ):
            with self.assertRaises(HTTPException) as context:
                main.submit_job(JobRequest(sim=sim))
            self.assertEqual(context.exception.status_code, 422)
        self.assertEqual(database.job_counts_by_status()["queued"], 0)

    def test_health_and_metrics_reflect_database_and_gpu_state(self):
        self.assertEqual(main.health(), {"status": "ok", "database": "ok"})
        job = main.submit_job(
            JobRequest(gpu_type="a100", sim={"duration_seconds": 0.05})
        )
        self.wait_for_status(job.id, Status.RUNNING)

        running_metrics = main.metrics()
        self.assertEqual(running_metrics["jobs"]["by_status"]["running"], 1)
        self.assertEqual(
            running_metrics["gpus"]["utilization"]["a100"]["allocated"], 1
        )

        self.wait_for_terminal(job.id)
        completed_metrics = main.metrics()
        self.assertEqual(completed_metrics["jobs"]["by_status"]["succeeded"], 1)
        self.assertEqual(
            completed_metrics["gpus"]["utilization"]["a100"]["allocated"], 0
        )


if __name__ == "__main__":
    unittest.main()
