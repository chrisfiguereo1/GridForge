import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import database
from models import Job, Status
from resource_manager import ResourceManager
from worker import Worker


class WorkerTests(unittest.TestCase):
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

    def create_scheduled_job(self, job_id, sim=None):
        job = Job(
            id=job_id,
            status=Status.SCHEDULED,
            gpu_type="a100",
            gpus=1,
            priority=0,
            sim=sim or {},
            created_at=time.time(),
        )
        database.save_job(job)
        return job

    def test_successful_execution_persists_and_releases_gpu(self):
        job = self.create_scheduled_job("job-1")
        manager = ResourceManager({"a100": 1})
        allocation_id = manager.allocate_resources("a100", 1)
        worker = Worker(manager)

        self.assertTrue(worker.submit(job, allocation_id))
        self.assertTrue(worker.wait_for_job(job.id, timeout=1))

        completed = database.get_job(job.id)
        self.assertEqual(completed.status, Status.SUCCEEDED)
        self.assertIsNone(completed.error)
        self.assertTrue(manager.check_availability("a100", 1))

    def test_failed_execution_persists_failure_and_releases_gpu(self):
        job = self.create_scheduled_job(
            "job-1", {"fail": True, "error": "simulation failed"}
        )
        manager = ResourceManager({"a100": 1})
        allocation_id = manager.allocate_resources("a100", 1)
        worker = Worker(manager)

        worker.submit(job, allocation_id)
        self.assertTrue(worker.wait_for_job(job.id, timeout=1))

        failed = database.get_job(job.id)
        self.assertEqual(failed.status, Status.FAILED)
        self.assertEqual(failed.error, "simulation failed")
        self.assertTrue(manager.check_availability("a100", 1))

    def test_duplicate_execution_is_rejected(self):
        job = self.create_scheduled_job("job-1", {"duration_seconds": 0.1})
        manager = ResourceManager({"a100": 2})
        first_allocation = manager.allocate_resources("a100", 1)
        second_allocation = manager.allocate_resources("a100", 1)
        worker = Worker(manager)

        self.assertTrue(worker.submit(job, first_allocation))
        self.assertFalse(worker.submit(job, second_allocation))
        manager.release_resources(second_allocation)
        self.assertTrue(worker.wait_for_job(job.id, timeout=1))

        self.assertEqual(database.get_job(job.id).status, Status.SUCCEEDED)
        self.assertTrue(manager.check_availability("a100", 2))


if __name__ == "__main__":
    unittest.main()
