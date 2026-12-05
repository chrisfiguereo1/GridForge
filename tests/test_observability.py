import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import database
from main import health, metrics
from observability import JsonFormatter
from resource_manager import ResourceManager


class ObservabilityTests(unittest.TestCase):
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

    def test_health_reports_database_and_metrics_report_zeroes_and_gpu_utilization(self):
        self.assertEqual(health(), {"status": "ok", "database": "ok"})

        manager = ResourceManager({"a100": 4})
        allocation_id = manager.allocate_resources("a100", 2, job_id="job-1")
        with patch("main.RESOURCE_MANAGER", manager):
            result = metrics()

        self.assertEqual(result["jobs"]["by_status"]["queued"], 0)
        self.assertEqual(result["gpus"]["utilization"]["a100"]["allocated"], 2)
        manager.release_resources(allocation_id, job_id="job-1")

    def test_json_formatter_emits_structured_event_fields(self):
        import logging

        record = logging.LogRecord(
            "gridforge", logging.INFO, __file__, 1, "submitted", (), None
        )
        record.event = "job_submitted"
        record.fields = {"job_id": "job-1"}

        payload = json.loads(JsonFormatter().format(record))

        self.assertEqual(payload["event"], "job_submitted")
        self.assertEqual(payload["job_id"], "job-1")
        self.assertEqual(payload["level"], "INFO")


if __name__ == "__main__":
    unittest.main()
