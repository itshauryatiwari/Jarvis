import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

import index.database as database
import main


class TaskRetrievalTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        temporary_root = Path(self.temporary_directory.name)
        self.core_root = temporary_root / "core"
        self.core_root.mkdir()

        self.database_path_patch = patch.object(
            database, "DATABASE_PATH", temporary_root / "task-retrieval.db"
        )
        self.core_root_patch = patch.object(main, "CORE_ROOT", self.core_root)
        self.storage_root_patch = patch.object(
            main, "CORE_STORAGE_ROOT", temporary_root / "CoreStorage"
        )
        self.database_path_patch.start()
        self.core_root_patch.start()
        self.storage_root_patch.start()
        database.initialize_database()
        self.project_one = main.create_project("Retrieval Project One")
        self.project_two = main.create_project("Retrieval Project Two")

    def tearDown(self):
        self.core_root_patch.stop()
        self.storage_root_patch.stop()
        self.database_path_patch.stop()
        self.temporary_directory.cleanup()

    def create_task(self, project, name, description="", parent_task_id=None):
        return main.create_task_endpoint(
            project["id"],
            main.TaskCreateRequest(
                name=name,
                description=description,
                parent_task_id=parent_task_id,
            ),
        )

    def test_multiple_tasks_are_filtered_to_the_requested_project(self):
        first = self.create_task(
            self.project_one, "First task", "First description"
        )
        second = self.create_task(self.project_one, "Second task")
        other_project_task = self.create_task(
            self.project_two, "Other project task"
        )

        results = main.list_project_tasks_endpoint(self.project_one["id"])

        self.assertEqual(len(results), 2)
        self.assertEqual(
            {task["id"] for task in results},
            {first["id"], second["id"]},
        )
        self.assertNotIn(
            other_project_task["id"], {task["id"] for task in results}
        )
        self.assertTrue(
            all(
                task["project_id"] == self.project_one["id"]
                for task in results
            )
        )

    def test_valid_project_without_tasks_returns_empty_list(self):
        self.assertEqual(
            main.list_project_tasks_endpoint(self.project_one["id"]),
            [],
        )

    def test_unknown_project_returns_404(self):
        with self.assertRaises(HTTPException) as raised:
            main.list_project_tasks_endpoint("project_does_not_exist")

        self.assertEqual(raised.exception.status_code, 404)
        self.assertEqual(raised.exception.detail, "Project not found")

    def test_blank_project_id_returns_400(self):
        with self.assertRaises(HTTPException) as raised:
            main.list_project_tasks_endpoint("   ")

        self.assertEqual(raised.exception.status_code, 400)
        self.assertEqual(
            raised.exception.detail, "Project ID cannot be empty"
        )

    def test_each_result_contains_the_complete_task_record(self):
        created = self.create_task(
            self.project_one,
            "Complete record",
            "All requested fields are present.",
        )

        results = main.list_project_tasks_endpoint(self.project_one["id"])

        self.assertEqual(len(results), 1)
        task = results[0]
        self.assertEqual(
            set(task),
            {
                "id",
                "project_id",
                "name",
                "description",
                "status",
                "created_at",
                "updated_at",
                "parent_task_id",
                "level",
            },
        )
        self.assertEqual(task, {key: created[key] for key in task})
        self.assertIsNone(task["parent_task_id"])
        self.assertEqual(task["level"], 0)

    def test_nested_tasks_return_correct_parent_ids_and_levels(self):
        parent = self.create_task(self.project_one, "Parent task")
        child = self.create_task(
            self.project_one,
            "Child task",
            parent_task_id=parent["id"],
        )
        grandchild = self.create_task(
            self.project_one,
            "Grandchild task",
            parent_task_id=child["id"],
        )

        results = main.list_project_tasks_endpoint(self.project_one["id"])
        by_id = {task["id"]: task for task in results}

        self.assertEqual(by_id[parent["id"]]["parent_task_id"], None)
        self.assertEqual(by_id[parent["id"]]["level"], 0)
        self.assertEqual(by_id[child["id"]]["parent_task_id"], parent["id"])
        self.assertEqual(by_id[child["id"]]["level"], 1)
        self.assertEqual(
            by_id[grandchild["id"]]["parent_task_id"], child["id"]
        )
        self.assertEqual(by_id[grandchild["id"]]["level"], 2)

    def test_missing_parent_returns_404(self):
        with self.assertRaises(HTTPException) as raised:
            self.create_task(
                self.project_one,
                "Orphan child",
                parent_task_id="task_does_not_exist",
            )

        self.assertEqual(raised.exception.status_code, 404)
        self.assertEqual(raised.exception.detail, "Parent task not found")
        self.assertEqual(
            main.list_project_tasks_endpoint(self.project_one["id"]), []
        )

    def test_parent_from_another_project_returns_400(self):
        other_project_parent = self.create_task(
            self.project_two, "Other project parent"
        )

        with self.assertRaises(HTTPException) as raised:
            self.create_task(
                self.project_one,
                "Invalid child",
                parent_task_id=other_project_parent["id"],
            )

        self.assertEqual(raised.exception.status_code, 400)
        self.assertEqual(
            raised.exception.detail,
            "Parent task must belong to the same project",
        )
        self.assertEqual(
            main.list_project_tasks_endpoint(self.project_one["id"]), []
        )

    def test_parent_and_child_statuses_are_independent(self):
        parent = self.create_task(self.project_one, "Parent task")
        child = self.create_task(
            self.project_one,
            "Child task",
            parent_task_id=parent["id"],
        )

        updated_parent = main.update_task_status_endpoint(
            parent["id"],
            main.TaskStatusUpdateRequest(status="completed"),
        )

        tasks = {
            task["id"]: task
            for task in main.list_project_tasks_endpoint(
                self.project_one["id"]
            )
        }

        self.assertEqual(updated_parent["status"], "completed")
        self.assertEqual(tasks[parent["id"]]["status"], "completed")
        self.assertEqual(tasks[child["id"]]["status"], "pending")

        main.update_task_status_endpoint(
            child["id"],
            main.TaskStatusUpdateRequest(status="blocked"),
        )

        tasks = {
            task["id"]: task
            for task in main.list_project_tasks_endpoint(
                self.project_one["id"]
            )
        }
        self.assertEqual(tasks[parent["id"]]["status"], "completed")
        self.assertEqual(tasks[child["id"]]["status"], "blocked")


if __name__ == "__main__":
    unittest.main()
