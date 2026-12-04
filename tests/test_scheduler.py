import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import database
from models import Job, Status
from resource_manager import ResourceManager
from scheduler import Scheduler


class SchedulerTests(unittest.TestCase):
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

    def save_job(self, job_id, priority, gpus=1, created_at=None, gpu_type="a100"):
        job = Job(
            id=job_id,
            gpu_type=gpu_type,
            gpus=gpus,
            priority=priority,
            sim={},
            created_at=created_at or time.time(),
        )
        database.save_job(job)
        return job

    def test_priority_ordering_with_fifo_for_equal_priorities(self):
        self.save_job("low", priority=1, created_at=1)
        self.save_job("high-first", priority=10, created_at=2)
        self.save_job("high-second", priority=10, created_at=3)

        scheduled = Scheduler(ResourceManager({"a100": 3})).schedule_queued_jobs()

        self.assertEqual(
            [job.id for job in scheduled], ["high-first", "high-second", "low"]
        )

    def test_insufficient_resources_leaves_job_queued(self):
        self.save_job("first", priority=10, gpus=2)
        self.save_job("second", priority=1, gpus=2)
        manager = ResourceManager({"a100": 2})

        scheduled = Scheduler(manager).schedule_queued_jobs()

        self.assertEqual([job.id for job in scheduled], ["first"])
        self.assertEqual(database.get_job("second").status, Status.QUEUED)
        self.assertFalse(manager.check_availability("a100", 1))

    def test_successful_scheduling_persists_status_and_reserves_resources(self):
        self.save_job("job-1", priority=5, gpus=2)
        manager = ResourceManager({"a100": 3})

        scheduled = Scheduler(manager).schedule_queued_jobs()

        self.assertEqual(scheduled[0].status, Status.SCHEDULED)
        self.assertEqual(database.get_job("job-1").status, Status.SCHEDULED)
        self.assertTrue(manager.check_availability("a100", 1))
        self.assertFalse(manager.check_availability("a100", 2))

    def test_failed_status_update_releases_resources(self):
        self.save_job("job-1", priority=5, gpus=2)
        manager = ResourceManager({"a100": 2})

        with patch.object(database, "save_job", side_effect=RuntimeError("database down")):
            with self.assertRaises(RuntimeError):
                Scheduler(manager).schedule_queued_jobs()

        self.assertTrue(manager.check_availability("a100", 2))
        self.assertEqual(database.get_job("job-1").status, Status.QUEUED)


if __name__ == "__main__":
    unittest.main()
