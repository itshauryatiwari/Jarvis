import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

import index.database as database
import main


class ProjectCreationAtomicityTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        temporary_root = Path(self.temporary_directory.name)
        self.core_root = temporary_root / "core"
        self.core_root.mkdir()
        self.database_path_patch = patch.object(
            database, "DATABASE_PATH", temporary_root / "test-core.db"
        )
        self.core_root_patch = patch.object(main, "CORE_ROOT", self.core_root)
        self.storage_root_patch = patch.object(
            main, "CORE_STORAGE_ROOT", temporary_root / "CoreStorage"
        )
        self.database_path_patch.start()
        self.core_root_patch.start()
        self.storage_root_patch.start()
        database.initialize_database()

    def tearDown(self):
        self.core_root_patch.stop()
        self.storage_root_patch.stop()
        self.database_path_patch.stop()
        self.temporary_directory.cleanup()

    def row_count(self, table_name):
        connection = database.get_connection()
        try:
            return connection.execute(
                f"SELECT COUNT(*) FROM {table_name}"
            ).fetchone()[0]
        finally:
            connection.close()

    def assert_no_project_state(self, project_id):
        self.assertIsNone(database.get_project(project_id))
        self.assertIsNone(database.get_entry(project_id))
        self.assertEqual(self.row_count("projects"), 0)
        self.assertEqual(self.row_count("entries"), 0)
        self.assertEqual(self.row_count("content_search"), 0)
        self.assertFalse((main.CORE_STORAGE_ROOT / "storage").exists())

    def test_success_creates_file_and_all_database_records(self):
        result = main.create_project("Atomic Project")

        context_file = main.CORE_STORAGE_ROOT / result["location"]
        self.assertTrue(context_file.is_file())
        self.assertEqual(result["id"], "project_atomic_project")
        self.assertEqual(self.row_count("projects"), 1)
        self.assertEqual(self.row_count("entries"), 1)
        self.assertEqual(self.row_count("content_search"), 1)
        self.assertEqual(database.get_project(result["id"])[1], "Atomic Project")
        self.assertEqual(database.get_entry(result["id"])[3], result["location"])

    def test_missing_core_root_is_created_for_valid_project(self):
        self.core_root.rmdir()

        result = main.create_project("RPG Game")

        self.assertEqual(result["id"], "project_rpg_game")
        self.assertTrue((main.CORE_STORAGE_ROOT / result["location"]).is_file())
        self.assertEqual(self.row_count("projects"), 1)
        self.assertEqual(self.row_count("entries"), 1)
        self.assertEqual(self.row_count("content_search"), 1)

    def test_folder_creation_failure_rolls_back_created_parent_directories(self):
        original_mkdir = Path.mkdir

        def fail_project_folder(path, *args, **kwargs):
            if path.name == "Folder_Failure":
                raise PermissionError("simulated project folder creation failure")
            return original_mkdir(path, *args, **kwargs)

        with patch.object(Path, "mkdir", new=fail_project_folder):
            with self.assertRaises(HTTPException) as raised:
                main.create_project("Folder Failure")

        self.assertEqual(raised.exception.status_code, 403)
        self.assert_no_project_state("project_folder_failure")

    def test_partial_context_file_write_is_removed_on_failure(self):
        original_open = Path.open

        class FailingWriter:
            def __init__(self, stream):
                self.stream = stream

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc_value, traceback):
                self.stream.close()
                return False

            def write(self, content):
                self.stream.write(content[:4])
                self.stream.flush()
                raise OSError("simulated partial write failure")

        def open_with_write_failure(path, *args, **kwargs):
            stream = original_open(path, *args, **kwargs)
            if path.name == "context.md":
                return FailingWriter(stream)
            return stream

        with patch.object(Path, "open", new=open_with_write_failure):
            with self.assertRaisesRegex(OSError, "simulated partial write failure"):
                main.create_project("Write Failure")

        self.assert_no_project_state("project_write_failure")

    def test_exclusive_context_file_collision_is_preserved(self):
        original_open = Path.open
        created_context_path = None

        def create_collision_before_exclusive_open(path, *args, **kwargs):
            nonlocal created_context_path
            if path.name == "context.md":
                created_context_path = path
                with open(path, "w", encoding="utf-8") as stream:
                    stream.write("preserve this concurrent file\n")
            return original_open(path, *args, **kwargs)

        with patch.object(Path, "open", new=create_collision_before_exclusive_open):
            with self.assertRaises(HTTPException) as raised:
                main.create_project("Context Collision")

        self.assertEqual(raised.exception.status_code, 409)
        self.assertIsNotNone(created_context_path)
        self.assertEqual(
            created_context_path.read_text(encoding="utf-8"),
            "preserve this concurrent file\n",
        )
        self.assertIsNone(database.get_project("project_context_collision"))
        self.assertIsNone(database.get_entry("project_context_collision"))
        self.assertEqual(self.row_count("content_search"), 0)

    def test_database_duplicate_collision_rolls_back_attempt_files(self):
        with patch.object(
            main,
            "create_project_bundle",
            side_effect=sqlite3.IntegrityError("simulated concurrent duplicate"),
        ):
            with self.assertRaises(HTTPException) as raised:
                main.create_project("Database Collision")

        self.assertEqual(raised.exception.status_code, 409)
        self.assert_no_project_state("project_database_collision")

    def test_mid_transaction_database_failures_roll_back_all_database_and_file_state(self):
        original_get_connection = database.get_connection

        class FailingConnection:
            def __init__(self, connection, failing_sql):
                self.connection = connection
                self.failing_sql = failing_sql

            def execute(self, sql, parameters=()):
                if self.failing_sql in sql.upper():
                    raise sqlite3.OperationalError("simulated database insert failure")
                return self.connection.execute(sql, parameters)

            def commit(self):
                return self.connection.commit()

            def rollback(self):
                return self.connection.rollback()

            def close(self):
                return self.connection.close()

        failure_cases = (
            ("INSERT INTO ENTRIES", "Entry Insert Failure", "project_entry_insert_failure"),
            (
                "INSERT INTO CONTENT_SEARCH",
                "FTS Insert Failure",
                "project_fts_insert_failure",
            ),
        )

        for failing_sql, name, project_id in failure_cases:
            with self.subTest(failing_sql=failing_sql):
                def failing_connection_factory():
                    return FailingConnection(original_get_connection(), failing_sql)

                with patch.object(
                    database,
                    "get_connection",
                    side_effect=failing_connection_factory,
                ):
                    with self.assertRaisesRegex(
                        sqlite3.OperationalError,
                        "simulated database insert failure",
                    ):
                        main.create_project(name)

                self.assert_no_project_state(project_id)

    def test_database_rollback_failure_preserves_project_markdown_for_recovery(self):
        original_get_connection = database.get_connection

        class RollbackFailingConnection:
            def __init__(self, connection):
                self.connection = connection

            def execute(self, sql, parameters=()):
                if sql.lstrip().upper().startswith("INSERT INTO CONTENT_SEARCH"):
                    raise sqlite3.OperationalError("simulated index failure")
                return self.connection.execute(sql, parameters)

            def __getattr__(self, name):
                return getattr(self.connection, name)

            def rollback(self):
                raise sqlite3.OperationalError("simulated rollback failure")

        with patch.object(
            database,
            "get_connection",
            side_effect=lambda: RollbackFailingConnection(original_get_connection()),
        ):
            with self.assertRaisesRegex(
                main.RecoveryRequiredError,
                "rollback failed.*recovery is required",
            ):
                main.create_project("Recovery Project")

        context_file = (
            main.CORE_STORAGE_ROOT
            / "storage"
            / "projects"
            / "Recovery_Project"
            / "context.md"
        )
        self.assertTrue(context_file.is_file())
        self.assertEqual(
            context_file.read_text(encoding="utf-8"),
            "# Recovery Project\n\nProject context goes here.\n",
        )
        self.assertIsNone(database.get_project("project_recovery_project"))
        self.assertIsNone(database.get_entry("project_recovery_project"))
        self.assertEqual(self.row_count("content_search"), 0)

    def test_duplicate_existing_file_and_records_remain_unchanged(self):
        project_id = "project_existing_project"
        project_folder = main.CORE_STORAGE_ROOT / "storage" / "projects" / "Existing_Project"
        context_file = project_folder / "context.md"
        context_file.parent.mkdir(parents=True)
        context_file.write_text("existing context\n", encoding="utf-8")
        database.create_project_record(
            project_id, "Existing Project", "active", "created-before-test"
        )
        database.add_entry(
            project_id,
            "project",
            "Existing Project",
            "storage/projects/Existing_Project/context.md",
        )
        database.index_document(project_id, "Existing Project", "existing indexed text")
        existing_project = database.get_project(project_id)
        existing_entry = database.get_entry(project_id)
        connection = database.get_connection()
        try:
            existing_search_row = connection.execute(
                "SELECT entry_id, name, content FROM content_search WHERE entry_id = ?",
                (project_id,),
            ).fetchone()
        finally:
            connection.close()

        with self.assertRaises(HTTPException) as raised:
            main.create_project("Existing Project")

        self.assertEqual(raised.exception.status_code, 409)
        self.assertEqual(context_file.read_text(encoding="utf-8"), "existing context\n")
        self.assertEqual(database.get_project(project_id), existing_project)
        self.assertEqual(database.get_entry(project_id), existing_entry)
        connection = database.get_connection()
        try:
            current_search_row = connection.execute(
                "SELECT entry_id, name, content FROM content_search WHERE entry_id = ?",
                (project_id,),
            ).fetchone()
        finally:
            connection.close()
        self.assertEqual(current_search_row, existing_search_row)
        self.assertEqual(self.row_count("projects"), 1)
        self.assertEqual(self.row_count("entries"), 1)
        self.assertEqual(self.row_count("content_search"), 1)


if __name__ == "__main__":
    unittest.main()
