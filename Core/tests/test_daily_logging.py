import sqlite3
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

import index.database as database
import main


class DailyLoggingTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        temporary_root = Path(self.temporary_directory.name)
        self.storage_root = temporary_root / "CoreStorage"
        self.database_path_patch = patch.object(
            database, "DATABASE_PATH", temporary_root / "core.db"
        )
        self.storage_root_patch = patch.object(
            main, "CORE_STORAGE_ROOT", self.storage_root
        )
        self.database_path_patch.start()
        self.storage_root_patch.start()
        database.initialize_database()
        self.project = main.create_project("Daily Log Project")

    def tearDown(self):
        self.storage_root_patch.stop()
        self.database_path_patch.stop()
        self.temporary_directory.cleanup()

    def rows_for_entry(self, entry_id):
        connection = database.get_connection()
        try:
            return connection.execute(
                "SELECT id, type, name, location FROM entries WHERE id = ?",
                (entry_id,),
            ).fetchall()
        finally:
            connection.close()

    def search_ids(self, query):
        return [row[0] for row in database.search_index(query)]

    def test_global_log_preserves_multiline_entries_order_and_index_visibility(self):
        first_text = "First line\nSecond line\n\nFourth line"
        second_text = "later unique log phrase"

        first = main.append_daily_log(first_text)
        second = main.append_daily_log(second_text)

        self.assertEqual(first["type"], "daily_log")
        self.assertIn("+05:30", first["timestamp"])
        self.assertRegex(first["location"], r"^storage/markdown/daily-log-\d{4}-\d{2}-\d{2}\.md$")
        local_date = datetime.fromisoformat(first["timestamp"]).date().isoformat()
        self.assertTrue(first["location"].endswith(f"daily-log-{local_date}.md"))
        log_path = self.storage_root / first["location"]
        content = log_path.read_text(encoding="utf-8")
        self.assertIn(first_text, content)
        self.assertIn(second_text, content)
        self.assertLess(content.index(first_text), content.index(second_text))
        self.assertEqual(first["id"], second["id"])
        self.assertIn(first["id"], self.search_ids("later"))
        self.assertEqual(main.read_document(first["id"])["content"], content)
        self.assertEqual(len(self.rows_for_entry(first["id"])), 1)

        database.initialize_database()
        self.assertEqual(main.read_document(first["id"])["content"], content)

    def test_project_logging_defaults_disabled_and_can_be_toggled_without_affecting_context(self):
        project_id = self.project["id"]
        connection = database.get_connection()
        try:
            self.assertEqual(
                connection.execute(
                    "SELECT logging_enabled FROM projects WHERE id = ?",
                    (project_id,),
                ).fetchone()[0],
                0,
            )
        finally:
            connection.close()

        with self.assertRaises(HTTPException) as disabled:
            main.append_daily_log("should not be written", project_id)
        self.assertEqual(disabled.exception.status_code, 409)
        self.assertFalse(
            (self.storage_root / "storage" / "projects" / "Daily_Log_Project" / "logs").exists()
        )

        self.assertEqual(main.set_project_logging(project_id, True)["logging_enabled"], True)
        project_log = main.append_daily_log("project log phrase", project_id)
        project_path = self.storage_root / project_log["location"]
        self.assertTrue(project_path.is_file())
        self.assertIn(project_id, project_log["id"])
        self.assertIn(project_log["id"], self.search_ids("project"))

        context_path = self.storage_root / self.project["location"]
        updated = main.update_project_context(project_id, "context remains available")
        self.assertEqual(updated["content"], "context remains available")

        self.assertEqual(main.set_project_logging(project_id, False)["logging_enabled"], False)
        with self.assertRaises(HTTPException) as disabled_again:
            main.append_daily_log("not appended", project_id)
        self.assertEqual(disabled_again.exception.status_code, 409)
        self.assertEqual(context_path.read_text(encoding="utf-8"), "context remains available")
        self.assertEqual(main.read_document(project_id)["content"], "context remains available")
        self.assertTrue(project_path.is_file())

        database.initialize_database()
        connection = database.get_connection()
        try:
            self.assertEqual(
                connection.execute(
                    "SELECT logging_enabled FROM projects WHERE id = ?",
                    (project_id,),
                ).fetchone()[0],
                0,
            )
        finally:
            connection.close()

    def test_missing_project_and_invalid_entries_are_rejected(self):
        for entry in ("", "   ", None):
            with self.subTest(entry=entry):
                with self.assertRaises(HTTPException) as raised:
                    main.append_daily_log(entry)
                self.assertEqual(raised.exception.status_code, 400)

        with self.assertRaises(HTTPException) as missing:
            main.append_daily_log("valid entry", "project_missing")
        self.assertEqual(missing.exception.status_code, 404)

        with self.assertRaises(HTTPException) as invalid_setting:
            main.set_project_logging(self.project["id"], "true")
        self.assertEqual(invalid_setting.exception.status_code, 400)

        with self.assertRaises(HTTPException) as missing_setting:
            main.set_project_logging("project_missing", True)
        self.assertEqual(missing_setting.exception.status_code, 404)

    def test_database_failure_after_markdown_append_rolls_back_only_new_block(self):
        original_append_indexed_log = main.append_indexed_log
        first = main.append_daily_log("preserved earlier entry")
        log_path = self.storage_root / first["location"]
        before = log_path.read_bytes()

        def fail_after_markdown(**kwargs):
            original_writer = kwargs["append_markdown"]

            def append_then_fail():
                original_writer()
                raise sqlite3.OperationalError("simulated index failure")

            kwargs["append_markdown"] = append_then_fail
            return original_append_indexed_log(**kwargs)

        with patch.object(main, "append_indexed_log", side_effect=fail_after_markdown):
            with self.assertRaises(sqlite3.OperationalError):
                main.append_daily_log("must be rolled back")

        self.assertEqual(log_path.read_bytes(), before)
        self.assertNotIn(b"must be rolled back", log_path.read_bytes())
        self.assertEqual(len(self.search_ids("preserved")), 1)
        self.assertEqual(self.search_ids('"must be rolled back"'), [])

    def test_failed_first_append_removes_new_markdown_file_and_entry(self):
        original_append_indexed_log = main.append_indexed_log

        def fail_after_markdown(**kwargs):
            original_writer = kwargs["append_markdown"]

            def append_then_fail():
                original_writer()
                raise sqlite3.OperationalError("simulated index failure")

            kwargs["append_markdown"] = append_then_fail
            return original_append_indexed_log(**kwargs)

        with patch.object(main, "append_indexed_log", side_effect=fail_after_markdown):
            with self.assertRaises(sqlite3.OperationalError):
                main.append_daily_log("first append rolls back")

        day_files = list((self.storage_root / "storage" / "markdown").glob("daily-log-*.md"))
        self.assertEqual(day_files, [])
        connection = database.get_connection()
        try:
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM entries WHERE type = 'daily_log'"
                ).fetchone()[0],
                0,
            )
        finally:
            connection.close()

    def test_database_rollback_failure_is_explicit_and_markdown_is_preserved(self):
        original_append_indexed_log = main.append_indexed_log
        original_get_connection = database.get_connection

        class RollbackFailingConnection:
            def __init__(self, connection):
                self.connection = connection

            def __getattr__(self, name):
                return getattr(self.connection, name)

            def rollback(self):
                raise sqlite3.OperationalError("simulated rollback failure")

        def fail_index_and_rollback(**kwargs):
            original_writer = kwargs["append_markdown"]

            def append_then_fail():
                original_writer()
                raise sqlite3.OperationalError("simulated index failure")

            kwargs["append_markdown"] = append_then_fail
            with patch.object(
                database,
                "get_connection",
                side_effect=lambda: RollbackFailingConnection(original_get_connection()),
            ):
                return original_append_indexed_log(**kwargs)

        with patch.object(main, "append_indexed_log", side_effect=fail_index_and_rollback):
            with self.assertRaisesRegex(
                main.RecoveryRequiredError,
                "rollback failed.*recovery is required",
            ):
                main.append_daily_log("entry requiring recovery")

        day_files = list((self.storage_root / "storage" / "markdown").glob("daily-log-*.md"))
        self.assertEqual(len(day_files), 1)
        self.assertIn(
            "entry requiring recovery",
            day_files[0].read_text(encoding="utf-8"),
        )


if __name__ == "__main__":
    unittest.main()
