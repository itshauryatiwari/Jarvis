import sqlite3
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

from fastapi import HTTPException
from pydantic import ValidationError

import index.database as database
import main


class TaskCreationTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        temporary_root = Path(self.temporary_directory.name)
        self.core_root = temporary_root / "core"
        self.core_root.mkdir()

        self.database_path_patch = patch.object(
            database, "DATABASE_PATH", temporary_root / "task-creation.db"
        )
        self.core_root_patch = patch.object(main, "CORE_ROOT", self.core_root)
        self.storage_root_patch = patch.object(
            main, "CORE_STORAGE_ROOT", temporary_root / "CoreStorage"
        )
        self.database_path_patch.start()
        self.core_root_patch.start()
        self.storage_root_patch.start()
        database.initialize_database()
        self.project = main.create_project("Task Creation Project")

    def tearDown(self):
        self.core_root_patch.stop()
        self.storage_root_patch.stop()
        self.database_path_patch.stop()
        self.temporary_directory.cleanup()

    def task_rows(self):
        connection = database.get_connection()
        try:
            return connection.execute(
                """
                SELECT id, project_id, name, description, status, created_at, updated_at
                FROM tasks ORDER BY created_at, id
                """
            ).fetchall()
        finally:
            connection.close()

    def test_create_task_generates_id_and_timestamps_and_persists_custom_description(self):
        request = main.TaskCreateRequest(
            name="Review schema",
            description="Check the project relationship and constraints.",
        )

        response = main.create_task_endpoint(self.project["id"], request)

        self.assertEqual(response["project_id"], self.project["id"])
        self.assertEqual(response["name"], "Review schema")
        self.assertEqual(
            response["description"],
            "Check the project relationship and constraints.",
        )
        self.assertEqual(response["status"], "pending")
        self.assertIsNone(response["parent_task_id"])
        self.assertEqual(response["level"], 0)
        self.assertTrue(response["id"].startswith("task_"))
        self.assertEqual(len(response["id"]), len("task_") + 32)
        UUID(hex=response["id"][len("task_"):])
        self.assertEqual(response["created_at"], response["updated_at"])
        datetime.fromisoformat(response["created_at"])

        self.assertEqual(
            self.task_rows(),
            [
                (
                    response["id"],
                    self.project["id"],
                    "Review schema",
                    "Check the project relationship and constraints.",
                    "pending",
                    response["created_at"],
                    response["updated_at"],
                )
            ],
        )

    def test_description_defaults_to_empty_string_and_status_defaults_to_pending(self):
        response = main.create_task_endpoint(
            self.project["id"], main.TaskCreateRequest(name="Unspecified details")
        )

        self.assertEqual(response["description"], "")
        self.assertEqual(response["status"], "pending")
        self.assertEqual(self.task_rows()[0][3:5], ("", "pending"))

    def test_invalid_or_missing_project_reference_returns_controlled_error(self):
        request = main.TaskCreateRequest(name="Task with no project")

        with self.assertRaises(HTTPException) as empty_id:
            main.create_task_endpoint("   ", request)
        self.assertEqual(empty_id.exception.status_code, 400)

        with self.assertRaises(HTTPException) as missing_project:
            main.create_task_endpoint("project_does_not_exist", request)
        self.assertEqual(missing_project.exception.status_code, 404)
        self.assertEqual(missing_project.exception.detail, "Project not found")
        self.assertEqual(self.task_rows(), [])

    def test_invalid_task_inputs_are_rejected_before_database_write(self):
        invalid_requests = (
            {},
            {"name": ""},
            {"name": "   "},
            {"name": None},
            {"name": 42},
            {"name": "N" * 201},
            {"name": "Valid name", "description": None},
            {"name": "Valid name", "description": 42},
            {"name": "Valid name", "description": "D" * 10001},
            {"name": "Valid name", "status": "completed"},
            {"name": "Valid name", "project_id": "project_other"},
        )

        for payload in invalid_requests:
            with self.subTest(payload=payload):
                with self.assertRaises(ValidationError):
                    main.TaskCreateRequest(**payload)

        self.assertEqual(self.task_rows(), [])

    def test_blank_parent_task_ids_are_rejected_before_database_write(self):
        for parent_task_id in ("", "   ", "\t"):
            with self.subTest(parent_task_id=repr(parent_task_id)):
                with self.assertRaises(ValidationError):
                    main.TaskCreateRequest(
                        name="Child task",
                        parent_task_id=parent_task_id,
                    )

        # None remains valid for a top-level task.
        request = main.TaskCreateRequest(name="Top-level task")
        self.assertIsNone(request.parent_task_id)
        self.assertEqual(self.task_rows(), [])

    def test_generated_task_id_collision_returns_409_without_replacing_existing_task(self):
        fixed_id = UUID("12345678123456781234567812345678")
        with patch.object(main, "uuid4", return_value=fixed_id):
            first = main.create_task_endpoint(
                self.project["id"], main.TaskCreateRequest(name="First task")
            )
            with self.assertRaises(HTTPException) as raised:
                main.create_task_endpoint(
                    self.project["id"], main.TaskCreateRequest(name="Second task")
                )

        self.assertEqual(raised.exception.status_code, 409)
        self.assertEqual(raised.exception.detail, "Generated task ID is already in use")
        self.assertEqual(len(self.task_rows()), 1)
        self.assertEqual(self.task_rows()[0][0], first["id"])
        self.assertEqual(self.task_rows()[0][2], "First task")

    def test_database_failures_are_not_misreported_as_client_errors(self):
        with patch.object(
            main,
            "create_task_record",
            side_effect=sqlite3.OperationalError("database is locked"),
        ):
            with self.assertRaisesRegex(sqlite3.OperationalError, "database is locked"):
                main.create_task_endpoint(
                    self.project["id"], main.TaskCreateRequest(name="Database issue")
                )

        self.assertEqual(self.task_rows(), [])


if __name__ == "__main__":
    unittest.main()
