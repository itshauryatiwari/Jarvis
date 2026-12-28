import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

from fastapi import HTTPException
from pydantic import ValidationError

import index.database as database
import main


class HandoffTests(unittest.TestCase):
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

    def tearDown(self):
        self.storage_root_patch.stop()
        self.database_path_patch.stop()
        self.temporary_directory.cleanup()

    def save(self, title="Resume Work", content="Continue with this unique handoff body."):
        request = main.HandoffSaveRequest(title=title, content=content)
        return main.save_handoff_endpoint(request)

    def test_save_uses_uuid_markdown_and_generic_find_read_search(self):
        handoff = self.save()
        handoff_uuid = UUID(handoff["id"].removeprefix("handoff_"))
        self.assertEqual(handoff["type"], "handoff")
        self.assertEqual(
            handoff["name"], f"Handoff: Resume Work [{handoff_uuid}]"
        )
        self.assertEqual(
            handoff["location"],
            f"storage/markdown/handoff-{handoff_uuid}.md",
        )

        path = self.storage_root / handoff["location"]
        expected_content = "# Resume Work\n\nContinue with this unique handoff body."
        self.assertEqual(path.read_text(encoding="utf-8"), expected_content)
        self.assertEqual(main.read(handoff["id"])["content"], expected_content)
        self.assertEqual(main.find_and_read(handoff["name"])["id"], handoff["id"])

        search_result = main.search("unique")
        self.assertEqual(
            [result["id"] for result in search_result["results"]],
            [handoff["id"]],
        )
        self.assertEqual(search_result["results"][0]["type"], "handoff")

    def test_duplicate_titles_create_separate_handoffs_without_overwriting(self):
        first = self.save("Repeated Title", "First body with unique marker alpha.")
        second = self.save("Repeated Title", "Second body with unique marker beta.")

        self.assertNotEqual(first["id"], second["id"])
        self.assertNotEqual(first["location"], second["location"])
        self.assertNotEqual(first["name"], second["name"])
        self.assertEqual(
            main.read(first["id"])["content"],
            "# Repeated Title\n\nFirst body with unique marker alpha.",
        )
        self.assertEqual(
            main.read(second["id"])["content"],
            "# Repeated Title\n\nSecond body with unique marker beta.",
        )
        results = main.search("Repeated")['results']
        matching_ids = {result["id"] for result in results}
        self.assertTrue({first["id"], second["id"]}.issubset(matching_ids))

    def test_blank_fields_are_rejected(self):
        for title, content in (("", "body"), ("  ", "body"), ("title", ""), ("title", " \n")):
            with self.subTest(title=title, content=content):
                with self.assertRaises(HTTPException) as raised:
                    main.save_handoff(title, content)
                self.assertEqual(raised.exception.status_code, 400)

        with self.assertRaises(ValidationError):
            main.HandoffSaveRequest(title="title", content="body", extra="no")

    def test_index_failure_removes_new_markdown_file(self):
        original_get_connection = database.get_connection

        class FtsFailingConnection:
            def __init__(self, connection):
                self.connection = connection

            def execute(self, query, parameters=()):
                if query.lstrip().upper().startswith("INSERT INTO CONTENT_SEARCH"):
                    raise sqlite3.OperationalError("simulated index failure")
                return self.connection.execute(query, parameters)

            def __getattr__(self, name):
                return getattr(self.connection, name)

        with patch.object(
            database,
            "get_connection",
            side_effect=lambda: FtsFailingConnection(original_get_connection()),
        ):
            with self.assertRaises(sqlite3.OperationalError):
                self.save()

        handoff_files = list(
            (self.storage_root / "storage" / "markdown").glob("handoff-*.md")
        )
        self.assertEqual(handoff_files, [])
        connection = database.get_connection()
        try:
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM entries WHERE type = 'handoff'"
                ).fetchone()[0],
                0,
            )
        finally:
            connection.close()

    def test_database_rollback_failure_preserves_handoff_markdown_for_recovery(self):
        original_get_connection = database.get_connection

        class RollbackFailingConnection:
            def __init__(self, connection):
                self.connection = connection

            def execute(self, query, parameters=()):
                if query.lstrip().upper().startswith("INSERT INTO CONTENT_SEARCH"):
                    raise sqlite3.OperationalError("simulated index failure")
                return self.connection.execute(query, parameters)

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
                self.save("Recovery Handoff", "preserve this Markdown")

        handoff_files = list(
            (self.storage_root / "storage" / "markdown").glob("handoff-*.md")
        )
        self.assertEqual(len(handoff_files), 1)
        self.assertEqual(
            handoff_files[0].read_text(encoding="utf-8"),
            "# Recovery Handoff\n\npreserve this Markdown",
        )

    def test_cleanup_failure_reports_possible_orphan(self):
        original_unlink = Path.unlink

        def fail_handoff_unlink(path, *args, **kwargs):
            if path.name.startswith("handoff-"):
                raise PermissionError("simulated cleanup denial")
            return original_unlink(path, *args, **kwargs)

        with patch.object(
            main,
            "create_handoff_record",
            side_effect=sqlite3.OperationalError("simulated index failure"),
        ), patch.object(Path, "unlink", new=fail_handoff_unlink):
            with self.assertRaisesRegex(RuntimeError, "possible orphaned handoff requires recovery"):
                self.save()

        handoff_files = list(
            (self.storage_root / "storage" / "markdown").glob("handoff-*.md")
        )
        self.assertEqual(len(handoff_files), 1)


if __name__ == "__main__":
    unittest.main()
