import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

import database
import main
from main import get_job, submit_job
from models import JobRequest, Status


class PersistenceTests(unittest.TestCase):
    def test_job_survives_a_new_database_connection(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "gridforge.db"
            with patch.object(database, "database_path", return_value=db_path):
                job = submit_job(
                    JobRequest(
                        gpu_type="any",
                        gpus=2,
                        priority=10,
                        sim={"duration_seconds": 0.01},
                    )
                )

                database_connection = database.get_connection()
                database_connection.close()

                restored = get_job(job.id)
                self.assertEqual(restored.id, job.id)
                self.assertEqual(restored.gpu_type, job.gpu_type)
                self.assertEqual(restored.gpus, job.gpus)
                self.assertIn(
                    restored.status,
                    {Status.SCHEDULED, Status.RUNNING, Status.SUCCEEDED},
                )
                self.assertTrue(main.WORKER.wait_for_job(job.id, timeout=1))

    def test_missing_job_returns_not_found(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "gridforge.db"
            with patch.object(database, "database_path", return_value=db_path):
                with self.assertRaises(HTTPException) as context:
                    get_job("missing")

                self.assertEqual(context.exception.status_code, 404)


if __name__ == "__main__":
    unittest.main()
