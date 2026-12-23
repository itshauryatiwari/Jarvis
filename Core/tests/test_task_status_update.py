import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from pydantic import ValidationError

import index.database as database
import main


class TaskStatusUpdateTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        temporary_root = Path(self.temporary_directory.name)
        self.core_root = temporary_root / "core"
        self.core_root.mkdir()

        self.database_path_patch = patch.object(
            database, "DATABASE_PATH", temporary_root / "task-status.db"
        )
        self.core_root_patch = patch.object(main, "CORE_ROOT", self.core_root)
        self.storage_root_patch = patch.object(
            main, "CORE_STORAGE_ROOT", temporary_root / "CoreStorage"
        )
        self.database_path_patch.start()
        self.core_root_patch.start()
        self.storage_root_patch.start()
        database.initialize_database()
        self.project = main.create_project("Status Update Project")
        self.task = main.create_task_endpoint(
            self.project["id"], main.TaskCreateRequest(name="Status test task")
        )
        self.original_updated_at = "2000-01-01T00:00:00"
        connection = database.get_connection()
        try:
            connection.execute(
                "UPDATE tasks SET updated_at = ? WHERE id = ?",
                (self.original_updated_at, self.task["id"]),
            )
            connection.commit()
        finally:
            connection.close()

    def tearDown(self):
        self.core_root_patch.stop()
        self.storage_root_patch.stop()
        self.database_path_patch.stop()
        self.temporary_directory.cleanup()

    def stored_task(self):
        connection = database.get_connection()
        try:
            return connection.execute(
                """
                SELECT id, project_id, name, description, status, created_at, updated_at
                FROM tasks WHERE id = ?
                """,
                (self.task["id"],),
            ).fetchone()
        finally:
            connection.close()

    def test_successful_status_update_persists_and_refreshes_updated_timestamp(self):
        request = main.TaskStatusUpdateRequest(status="in_progress")

        response = main.update_task_status_endpoint(self.task["id"], request)
        persisted = self.stored_task()

        self.assertEqual(response["id"], self.task["id"])
        self.assertEqual(response["project_id"], self.project["id"])
        self.assertEqual(response["name"], "Status test task")
        self.assertEqual(response["description"], "")
        self.assertEqual(response["status"], "in_progress")
        self.assertEqual(response["created_at"], self.task["created_at"])
        self.assertNotEqual(response["updated_at"], self.original_updated_at)
        datetime.fromisoformat(response["updated_at"])
        self.assertEqual(persisted[4], "in_progress")
        self.assertEqual(persisted[6], response["updated_at"])

    def test_each_allowed_status_is_accepted_without_transition_restrictions(self):
        for status in ("completed", "pending", "blocked", "in_progress"):
            with self.subTest(status=status):
                response = main.update_task_status_endpoint(
                    self.task["id"],
                    main.TaskStatusUpdateRequest(status=status),
                )
                self.assertEqual(response["status"], status)
                self.assertEqual(self.stored_task()[4], status)

    def test_invalid_statuses_are_rejected_without_modifying_task(self):
        original = self.stored_task()
        invalid_statuses = ("", "PENDING", "queued", None, 1)

        for status in invalid_statuses:
            with self.subTest(status=status):
                with self.assertRaises(ValidationError):
                    main.TaskStatusUpdateRequest(status=status)

        self.assertEqual(self.stored_task(), original)

    def test_blank_task_id_returns_400_without_modifying_task(self):
        original = self.stored_task()

        with self.assertRaises(HTTPException) as raised:
            main.update_task_status_endpoint(
                "   ", main.TaskStatusUpdateRequest(status="completed")
            )

        self.assertEqual(raised.exception.status_code, 400)
        self.assertEqual(raised.exception.detail, "Task ID cannot be empty")
        self.assertEqual(self.stored_task(), original)

    def test_unknown_task_id_returns_404_without_modifying_existing_task(self):
        original = self.stored_task()

        with self.assertRaises(HTTPException) as raised:
            main.update_task_status_endpoint(
                "task_does_not_exist",
                main.TaskStatusUpdateRequest(status="completed"),
            )

        self.assertEqual(raised.exception.status_code, 404)
        self.assertEqual(raised.exception.detail, "Task not found")
        self.assertEqual(self.stored_task(), original)


if __name__ == "__main__":
    unittest.main()
