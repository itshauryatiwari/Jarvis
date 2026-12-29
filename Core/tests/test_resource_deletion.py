import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

import index.database as database
import main


class ResourceDeletionTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.temporary_root = Path(self.temporary_directory.name)
        self.storage_root = self.temporary_root / "CoreStorage"
        self.database_path_patch = patch.object(
            database, "DATABASE_PATH", self.temporary_root / "index" / "core.db"
        )
        self.storage_root_patch = patch.object(
            main, "CORE_STORAGE_ROOT", self.storage_root
        )
        self.database_path_patch.start()
        self.storage_root_patch.start()
        database.initialize_database()

    def tearDown(self):
        self.storage_root_patch.stop()
        self.database_path_patch.stop()
        self.temporary_directory.cleanup()

    def add_document(self, entry_id, name, location, content, parent_id=None):
        path = self.storage_root / location
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        database.add_entry(
            entry_id,
            "document",
            name,
            location,
            parent_id=parent_id,
        )
        database.index_document(entry_id, name, content)
        return path

    def search_ids(self, query):
        return [row[0] for row in database.search_index(query)]

    def task_ids(self):
        connection = database.get_connection()
        try:
            return {
                row[0]
                for row in connection.execute("SELECT id FROM tasks").fetchall()
            }
        finally:
            connection.close()

    def test_individual_document_and_handoff_deletion_preserves_other_resources(self):
        document_path = self.add_document(
            "document_to_delete",
            "Delete me",
            "storage/markdown/delete-me.md",
            "deletiontargetphrase",
        )
        other_document_path = self.add_document(
            "document_to_keep",
            "Keep me",
            "storage/markdown/keep-me.md",
            "unrelateddocumentphrase",
        )
        global_log = main.append_log("globaldailylogpreservationphrase")
        handoff = main.save_handoff("Delete this handoff", "handoffdeletionphrase")
        handoff_path = self.storage_root / handoff["location"]

        self.assertEqual(
            main.delete_resource("document", "document_to_delete"),
            {"resource_type": "document", "resource_id": "document_to_delete"},
        )
        self.assertFalse(document_path.exists())
        self.assertIsNone(database.get_entry("document_to_delete"))
        self.assertNotIn("document_to_delete", self.search_ids("deletiontargetphrase"))
        self.assertTrue(other_document_path.is_file())
        self.assertEqual(main.read_document("document_to_keep")["content"], "unrelateddocumentphrase")

        main.delete_resource("handoff", handoff["id"])
        self.assertFalse(handoff_path.exists())
        self.assertIsNone(database.get_entry(handoff["id"]))
        self.assertNotIn(handoff["id"], self.search_ids("handoffdeletionphrase"))
        self.assertTrue(other_document_path.is_file())
        self.assertEqual(main.read_document(global_log["id"])["content"], global_log["content"])

    def test_task_deletion_includes_owned_descendants_only(self):
        project = main.create_project("Task Deletion Project")
        parent = main.create_task(
            project["id"], main.TaskCreateRequest(name="Parent task")
        )
        child = main.create_task(
            project["id"],
            main.TaskCreateRequest(name="Child task", parent_task_id=parent["id"]),
        )
        unrelated = main.create_task(
            project["id"], main.TaskCreateRequest(name="Unrelated task")
        )

        main.delete_resource("task", parent["id"])

        remaining = self.task_ids()
        self.assertNotIn(parent["id"], remaining)
        self.assertNotIn(child["id"], remaining)
        self.assertIn(unrelated["id"], remaining)

    def test_project_deletion_recursively_removes_project_resources_and_preserves_unrelated_data(self):
        project = main.create_project("Recursive Delete Project")
        main.set_project_logging(project["id"], True)
        project_log = main.append_log("projectlogdeletionmarker", project["id"])
        project_file = self.add_document(
            "project_child_document",
            "Project child",
            "storage/projects/Recursive_Delete_Project/docs/child.md",
            "projectchilddeletionmarker",
            parent_id=project["id"],
        )
        nested_file = self.add_document(
            "nested_project_document",
            "Nested project child",
            "storage/projects/Recursive_Delete_Project/docs/nested.md",
            "nestedprojectdeletionmarker",
            parent_id="project_child_document",
        )
        parent_task = main.create_task(
            project["id"], main.TaskCreateRequest(name="Project task")
        )
        child_task = main.create_task(
            project["id"],
            main.TaskCreateRequest(name="Nested task", parent_task_id=parent_task["id"]),
        )
        global_log = main.append_log("globaldailylogmustremain")

        unrelated_project = main.create_project("Unrelated Keep Project")
        unrelated_file = self.add_document(
            "unrelated_project_document",
            "Unrelated project file",
            "storage/projects/Unrelated_Keep_Project/docs/keep.md",
            "unrelatedprojectpreservationmarker",
            parent_id=unrelated_project["id"],
        )
        unrelated_task = main.create_task(
            unrelated_project["id"],
            main.TaskCreateRequest(name="Unrelated project task"),
        )
        handoff = main.save_handoff("Unrelated handoff", "unrelatedhandoffmarker")
        project_folder = self.storage_root / "storage" / "projects" / "Recursive_Delete_Project"

        main.delete_resource("project", project["id"])

        self.assertFalse(project_folder.exists())
        for entry_id in (
            project["id"],
            "project_child_document",
            "nested_project_document",
            project_log["id"],
        ):
            self.assertIsNone(database.get_entry(entry_id))
        for query in (
            "projectchilddeletionmarker",
            "nestedprojectdeletionmarker",
            "projectlogdeletionmarker",
        ):
            self.assertEqual(self.search_ids(query), [])

        remaining_task_ids = self.task_ids()
        self.assertNotIn(parent_task["id"], remaining_task_ids)
        self.assertNotIn(child_task["id"], remaining_task_ids)
        self.assertIn(unrelated_task["id"], remaining_task_ids)
        self.assertEqual(main.read_document(global_log["id"])["content"], global_log["content"])
        self.assertEqual(
            main.read_document(unrelated_project["id"])["type"], "project"
        )
        self.assertTrue(unrelated_file.is_file())
        self.assertEqual(
            main.read_document("unrelated_project_document")["content"],
            "unrelatedprojectpreservationmarker",
        )
        self.assertEqual(main.read_document(handoff["id"])["type"], "handoff")

    def test_database_commit_failure_restores_markdown_and_keeps_index_consistent(self):
        document_path = self.add_document(
            "rollback_document",
            "Rollback document",
            "storage/markdown/rollback.md",
            "rollbackconsistencyphrase",
        )
        original_get_connection = database.get_connection

        class CommitFailingConnection:
            def __init__(self, connection):
                self.connection = connection

            def __getattr__(self, name):
                return getattr(self.connection, name)

            def commit(self):
                raise sqlite3.OperationalError("simulated deletion commit failure")

        with patch.object(
            database,
            "get_connection",
            side_effect=lambda: CommitFailingConnection(original_get_connection()),
        ):
            with self.assertRaisesRegex(
                sqlite3.OperationalError, "simulated deletion commit failure"
            ):
                main.delete_resource("document", "rollback_document")

        self.assertTrue(document_path.is_file())
        self.assertEqual(document_path.read_text(encoding="utf-8"), "rollbackconsistencyphrase")
        self.assertIsNotNone(database.get_entry("rollback_document"))
        self.assertIn("rollback_document", self.search_ids("rollbackconsistencyphrase"))

    def test_individual_resource_with_indexed_children_is_rejected_without_changes(self):
        parent_path = self.add_document(
            "parent_document",
            "Parent document",
            "storage/markdown/parent.md",
            "parentdocumentphrase",
        )
        child_path = self.add_document(
            "child_document",
            "Child document",
            "storage/markdown/child.md",
            "childdocumentphrase",
            parent_id="parent_document",
        )

        with self.assertRaises(HTTPException) as conflict:
            main.delete_resource("document", "parent_document")

        self.assertEqual(conflict.exception.status_code, 409)
        self.assertTrue(parent_path.is_file())
        self.assertTrue(child_path.is_file())
        self.assertIsNotNone(database.get_entry("parent_document"))
        self.assertIsNotNone(database.get_entry("child_document"))


if __name__ == "__main__":
    unittest.main()
