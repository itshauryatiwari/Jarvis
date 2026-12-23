import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

import index.database as database
import main


class ProjectContextUpdateTests(unittest.TestCase):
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

        self.project = main.create_project("Context Test")
        self.context_file = main.CORE_STORAGE_ROOT / self.project["location"]

    def tearDown(self):
        self.core_root_patch.stop()
        self.storage_root_patch.stop()
        self.database_path_patch.stop()
        self.temporary_directory.cleanup()

    def test_update_changes_markdown_and_search_index(self):
        old_phrase = "old_context_phrase"
        new_phrase = "new_context_phrase"

        self.context_file.write_text(old_phrase, encoding="utf-8")
        database.update_indexed_document(
            self.project["id"], self.project["name"], old_phrase
        )

        result = main.update_project_context(self.project["id"], new_phrase)

        self.assertEqual(self.context_file.read_text(encoding="utf-8"), new_phrase)
        self.assertEqual(result["content"], new_phrase)
        self.assertEqual(database.search_index(old_phrase), [])
        self.assertEqual(
            database.search_index(new_phrase)[0][0], self.project["id"]
        )

    def test_empty_context_is_rejected(self):
        with self.assertRaises(HTTPException) as raised:
            main.update_project_context(self.project["id"], "   ")

        self.assertEqual(raised.exception.status_code, 400)

    def test_missing_project_is_rejected(self):
        with self.assertRaises(HTTPException) as raised:
            main.update_project_context("project_missing", "some context")

        self.assertEqual(raised.exception.status_code, 404)

    def test_index_failure_restores_original_markdown(self):
        original_content = "original_context_phrase"
        self.context_file.write_text(original_content, encoding="utf-8")
        database.update_indexed_document(
            self.project["id"], self.project["name"], original_content
        )

        with patch.object(
            main,
            "update_indexed_document",
            side_effect=RuntimeError("simulated index failure"),
        ):
            with self.assertRaises(RuntimeError):
                main.update_project_context(
                    self.project["id"], "replacement_context_phrase"
                )

        self.assertEqual(
            self.context_file.read_text(encoding="utf-8"), original_content
        )
        self.assertEqual(len(database.search_index(original_content)), 1)
        self.assertEqual(database.search_index("replacement_context_phrase"), [])
    
    def test_storage_write_failure_preserves_original_content(self):
        original_content = "original_context_phrase"
        self.context_file.write_text(original_content, encoding="utf-8")
        database.update_indexed_document(
            self.project["id"], self.project["name"], original_content
        )

        with patch.object(
            main,
            "_atomic_write_text",
            side_effect=OSError("simulated storage failure"),
        ):
            with self.assertRaises(HTTPException) as raised:
                main.update_project_context(
                    self.project["id"], "replacement_context_phrase"
                )

        self.assertEqual(raised.exception.status_code, 500)
        self.assertEqual(
            self.context_file.read_text(encoding="utf-8"), original_content
        )
        self.assertEqual(len(database.search_index(original_content)), 1)
        self.assertEqual(database.search_index("replacement_context_phrase"), [])


    def test_rollback_failure_reports_possible_inconsistency(self):
        original_content = "original_context_phrase"
        self.context_file.write_text(original_content, encoding="utf-8")
        database.update_indexed_document(
            self.project["id"], self.project["name"], original_content
        )

        def fail_both_writes(file_path, content):
            if content == "replacement_context_phrase":
                file_path.write_text(content, encoding="utf-8")
                return
            raise OSError("simulated rollback failure")

        with patch.object(main, "_atomic_write_text", side_effect=fail_both_writes):
            with patch.object(
                main,
                "update_indexed_document",
                side_effect=RuntimeError("simulated index failure"),
            ):
                with self.assertRaisesRegex(
                    RuntimeError, "rollback also failed"
                ):
                    main.update_project_context(
                        self.project["id"], "replacement_context_phrase"
                    )

        # The test confirms that the inconsistency is reported, not hidden.
        self.assertEqual(
            self.context_file.read_text(encoding="utf-8"),
            "replacement_context_phrase",
        )
        self.assertEqual(len(database.search_index(original_content)), 1)


    def test_temporary_write_failure_does_not_leave_temp_files(self):
        original_content = "original_context_phrase"
        self.context_file.write_text(original_content, encoding="utf-8")

        with patch.object(
            main.tempfile,
            "NamedTemporaryFile",
            side_effect=OSError("simulated temporary-file failure"),
        ):
            with self.assertRaises(OSError):
                main._atomic_write_text(
                    self.context_file, "replacement_context_phrase"
                )

        self.assertEqual(
            self.context_file.read_text(encoding="utf-8"), original_content
        )
        leftovers = list(
            self.context_file.parent.glob(f".{self.context_file.name}.*.tmp")
        )
        self.assertEqual(leftovers, [])

if __name__ == "__main__":
    unittest.main()
