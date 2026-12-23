import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

import index.database as database
import main


class DocumentPathSecurityTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.temporary_root = Path(self.temporary_directory.name)
        self.core_root = self.temporary_root / "core"
        self.core_root.mkdir()
        self.database_path_patch = patch.object(
            database, "DATABASE_PATH", self.temporary_root / "test-core.db"
        )
        self.core_root_patch = patch.object(main, "CORE_ROOT", self.core_root)
        self.storage_root_patch = patch.object(
            main, "CORE_STORAGE_ROOT", self.temporary_root / "CoreStorage"
        )
        self.database_path_patch.start()
        self.core_root_patch.start()
        self.storage_root_patch.start()
        database.initialize_database()
        (main.CORE_STORAGE_ROOT / "storage" / "markdown").mkdir(parents=True)
        self.external_file = self.temporary_root / "outside.md"
        self.external_file.write_text("temporary outside content", encoding="utf-8")

    def tearDown(self):
        self.core_root_patch.stop()
        self.storage_root_patch.stop()
        self.database_path_patch.stop()
        self.temporary_directory.cleanup()

    def register_document(self, document_id, location):
        database.add_entry(
            entry_id=document_id,
            entry_type="document",
            name=document_id,
            location=location,
        )

    def assert_forbidden_location(self, document_id, location):
        self.register_document(document_id, location)

        with self.assertRaises(HTTPException) as raised:
            main.read(document_id)

        self.assertEqual(raised.exception.status_code, 403)
        self.assertEqual(
            raised.exception.detail,
            "Access to this document path is forbidden",
        )
        self.assertNotIn(str(self.temporary_root), raised.exception.detail)

    def test_valid_in_core_markdown_path_is_read(self):
        document_path = main.CORE_STORAGE_ROOT / "storage" / "markdown" / "inside.md"
        document_path.write_text("safe in-Core content", encoding="utf-8")
        self.register_document("safe_doc", "storage/markdown/inside.md")

        result = main.read_document("safe_doc")

        self.assertEqual(result["content"], "safe in-Core content")
        self.assertEqual(result["location"], "storage/markdown/inside.md")

    def test_parent_traversal_paths_are_forbidden(self):
        traversal_locations = (
            "../outside.md",
            "storage/../outside.md",
            r"..\outside.md",
        )

        for index, location in enumerate(traversal_locations):
            with self.subTest(location=location):
                self.assert_forbidden_location(f"traversal_{index}", location)

    def test_absolute_external_path_is_forbidden(self):
        self.assert_forbidden_location("absolute_external", str(self.external_file))

    def test_symlink_to_outside_core_is_forbidden_when_supported(self):
        external_directory = self.temporary_root / "external"
        external_directory.mkdir()
        (external_directory / "linked.md").write_text(
            "temporary symlink target", encoding="utf-8"
        )
        link_path = main.CORE_STORAGE_ROOT / "storage" / "markdown" / "linked_directory"

        try:
            link_path.symlink_to(external_directory, target_is_directory=True)
        except (NotImplementedError, OSError) as exc:
            self.skipTest(f"Directory symlink creation is unavailable: {exc}")

        self.assert_forbidden_location(
            "symlink_escape",
            "storage/markdown/linked_directory/linked.md",
        )


if __name__ == "__main__":
    unittest.main()
