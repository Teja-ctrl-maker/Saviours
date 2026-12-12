from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.app.db import save
from backend.app.main import app


class WorkspaceOverviewTests(unittest.TestCase):
    def test_workspace_uses_persisted_records_and_requires_key(self):
        with TemporaryDirectory() as directory:
            db_path = Path(directory) / "incidents.sqlite"
            with (patch("backend.app.main.DATABASE_PATH", db_path),
                  patch("backend.app.db.DATABASE_PATH", db_path),
                  patch("backend.app.email_approvals.APPROVAL_API_KEY", "test-overview"),
                  TestClient(app) as client):
                url = "/api/v1/overview"
                headers = {"X-API-Key": "test-overview"}
                self.assertEqual(client.get(url).status_code, 401)
                self.assertEqual(client.get(url, headers=headers).json()["total"], 0)
                date = datetime.now(timezone(timedelta(hours=5, minutes=30))).date().isoformat()
                for index, (status, exposure) in enumerate((
                    ("COMPLETED", "250.25"), ("PAUSED_HITL_REQUIRED", None), ("COMPLETED", "80.10"),
                )):
                    save(f"incident-{index}", status, {"as_of_ist": date, "notice_text": "private"},
                         {"note": "private"}, {"summary": "private", "affected_pos": [f"PO-{index}"],
                         "financial_breakdown": {"total_exposure": exposure}})
                response = client.get(url, headers=headers)
                self.assertEqual(response.headers["cache-control"], "no-store")
                found = response.json()
                self.assertEqual((found["total"], found["pending"], found["completed"]), (3, 1, 2))
                self.assertEqual((found["exposure"], found["unknown_exposure"]), ("330.35", 1))
                self.assertEqual(found["daily"][date], 3)
                self.assertEqual(found["recent"][0]["report"]["affected_pos"], ["PO-2"])
                self.assertNotIn("private", response.text)

                missing = Path(directory) / "missing.sqlite"
                with patch("backend.app.db.DATABASE_PATH", missing):
                    self.assertEqual(client.get(url, headers=headers).status_code, 503)
                self.assertFalse(missing.exists())
