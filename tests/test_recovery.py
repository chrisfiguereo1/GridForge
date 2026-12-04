import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import database
from models import Job, Status
from resource_manager import ResourceManager
from scheduler import Scheduler
from worker import Worker


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp_directory = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_directory.name) / "gridforge.db"
        self.database_path_patch = patch.object(
            database, "database_path", return_value=self.db_path
        )
        self.database_path_patch.start()
        database.init_db()

    def tearDown(self):
        self.database_path_patch.stop()
        self.temp_directory.cleanup()

    def save_job(self, job_id, status=Status.QUEUED, attempts=0, sim=None):
        job = Job(
            id=job_id,
            status=status,
            gpu_type="a100",
            gpus=1,
            priority=0,
            sim=sim or {},
            created_at=time.time(),
            attempts=attempts,
        )
        database.save_job(job)
        return job

    def make_runtime(self, inventory=None):
        manager = ResourceManager(inventory or {"a100": 1})
        worker = Worker(manager, retry_delay=0.001)
        scheduler = Scheduler(manager, on_scheduled=worker.submit)
        worker.on_resources_available = scheduler.schedule_queued_jobs
        return manager, worker, scheduler

    def wait_for_status(self, job_id, status, timeout=1):
        deadline = time.time() + timeout
        while time.time() < deadline:
            job = database.get_job(job_id)
            if job is not None and job.status == status:
                return job
            time.sleep(0.005)
        self.fail(f"job {job_id} did not reach {status}")

    def test_failed_jobs_retry_at_most_three_total_attempts(self):
        self.save_job("job-1", sim={"fail": True})
        manager, worker, scheduler = self.make_runtime()

        scheduler.schedule_queued_jobs()
        failed = self.wait_for_status("job-1", Status.FAILED)

        self.assertEqual(failed.attempts, 3)
        self.assertTrue(manager.check_availability("a100", 1))
        self.assertTrue(worker.wait_for_job("job-1", timeout=1))

    def test_interrupted_jobs_are_requeued_and_recovered(self):
        self.save_job("scheduled", status=Status.SCHEDULED, attempts=1)
        self.save_job("running", status=Status.RUNNING, attempts=1)
        manager, worker, scheduler = self.make_runtime({"a100": 2})

        database.recover_interrupted_jobs()
        scheduler.schedule_queued_jobs()

        scheduled = self.wait_for_status("scheduled", Status.SUCCEEDED)
        running = self.wait_for_status("running", Status.SUCCEEDED)

        self.assertEqual(scheduled.attempts, 2)
        self.assertEqual(running.attempts, 2)
        self.assertTrue(manager.check_availability("a100", 2))
        self.assertTrue(worker.wait_for_job("scheduled", timeout=1))
        self.assertTrue(worker.wait_for_job("running", timeout=1))

    def test_released_gpu_automatically_reschedules_queued_job(self):
        self.save_job("first", sim={"duration_seconds": 0.03})
        self.save_job("second")
        manager, worker, scheduler = self.make_runtime()

        scheduler.schedule_queued_jobs()
        first = self.wait_for_status("first", Status.SUCCEEDED)
        second = self.wait_for_status("second", Status.SUCCEEDED)

        self.assertEqual(first.attempts, 1)
        self.assertEqual(second.attempts, 1)
        self.assertTrue(manager.check_availability("a100", 1))
        self.assertTrue(worker.wait_for_job("second", timeout=1))

    def test_existing_database_gets_attempts_column(self):
        with sqlite3.connect(self.db_path) as connection:
            connection.execute("DROP TABLE jobs")
            connection.execute(
                """
                CREATE TABLE jobs (
                    id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    gpu_type TEXT NOT NULL,
                    gpus INTEGER NOT NULL,
                    priority INTEGER NOT NULL,
                    sim TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    error TEXT
                )
                """
            )

        database.init_db()
        columns = {
            row[1]
            for row in sqlite3.connect(self.db_path).execute("PRAGMA table_info(jobs)")
        }
        self.assertIn("attempts", columns)


if __name__ == "__main__":
    unittest.main()
