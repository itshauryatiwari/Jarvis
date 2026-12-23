import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

import index.database as database
import main


class ProjectValidationTests(unittest.TestCase):
    def setUp(self):
        self.temp_directory = tempfile.TemporaryDirectory()
        temporary_root = Path(self.temp_directory.name)
        self.database_path_patch = patch.object(
            database, "DATABASE_PATH", temporary_root / "core.db"
        )
        self.core_root_patch = patch.object(main, "CORE_ROOT", temporary_root / "core")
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
        self.temp_directory.cleanup()

    def count_rows(self, table_name):
        connection = database.get_connection()
        try:
            return connection.execute(
                f"SELECT COUNT(*) FROM {table_name}"
            ).fetchone()[0]
        finally:
            connection.close()

    def test_valid_name_creates_project_records_and_context_file(self):
        result = main.create_project("RPG Game")

        self.assertEqual(result["id"], "project_rpg_game")
        self.assertEqual(result["type"], "project")
        self.assertEqual(result["name"], "RPG Game")
        self.assertTrue(result["id"].startswith("project_"))
        self.assertTrue((main.CORE_STORAGE_ROOT / result["location"]).is_file())
        self.assertEqual(database.get_project(result["id"])[1], "RPG Game")
        self.assertEqual(database.get_entry(result["id"])[2], "RPG Game")

        dotted_name = main.create_project("Project.v2")
        self.assertEqual(dotted_name["id"], "project_project_v2")
        self.assertTrue((main.CORE_STORAGE_ROOT / dotted_name["location"]).is_file())

    def test_invalid_names_return_http_400_without_creating_records_or_paths(self):
        invalid_names = (
            "",
            "   ",
            None,
            "../escape",
            r"..\escape",
            "nested/name",
            r"nested\name",
            "CON",
            "CON.txt",
            "bad:name",
            "bad\nname",
            "..hidden",
            "folder.",
            " name",
            "name ",
            "A" * 101,
        )

        for name in invalid_names:
            with self.subTest(name=name):
                with self.assertRaises(HTTPException) as raised:
                    main.create_project_endpoint(name)
                self.assertEqual(raised.exception.status_code, 400)

        self.assertEqual(self.count_rows("projects"), 0)
        self.assertEqual(self.count_rows("entries"), 0)
        self.assertFalse((main.CORE_STORAGE_ROOT / "storage" / "projects").exists())

    def test_generated_id_collision_does_not_overwrite_or_reuse_project(self):
        first = main.create_project("RPG Game")
        context_path = main.CORE_STORAGE_ROOT / first["location"]
        original_content = context_path.read_text(encoding="utf-8")

        with self.assertRaises(HTTPException) as raised:
            main.create_project_endpoint("RPG_Game")

        self.assertEqual(raised.exception.status_code, 409)
        self.assertEqual(context_path.read_text(encoding="utf-8"), original_content)
        self.assertEqual(self.count_rows("projects"), 1)
        self.assertEqual(self.count_rows("entries"), 1)

    def test_existing_entry_id_collision_is_rejected(self):
        database.add_entry(
            entry_id="project_existing_name",
            entry_type="document",
            name="Existing Record",
            location="storage/existing.md",
        )

        with self.assertRaises(HTTPException) as raised:
            main.create_project("Existing Name")

        self.assertEqual(raised.exception.status_code, 409)
        self.assertIsNone(database.get_project("project_existing_name"))
        self.assertEqual(database.get_entry("project_existing_name")[2], "Existing Record")
        self.assertFalse((main.CORE_STORAGE_ROOT / "storage" / "projects").exists())

    def test_existing_storage_directory_is_not_reused_or_overwritten(self):
        context_path = (
            main.CORE_STORAGE_ROOT
            / "storage"
            / "projects"
            / "Already_There"
            / "context.md"
        )
        context_path.parent.mkdir(parents=True)
        context_path.write_text("leave unchanged\n", encoding="utf-8")

        with self.assertRaises(HTTPException) as raised:
            main.create_project("Already There")

        self.assertEqual(raised.exception.status_code, 409)
        self.assertEqual(context_path.read_text(encoding="utf-8"), "leave unchanged\n")
        self.assertIsNone(database.get_project("project_already_there"))
        self.assertEqual(self.count_rows("entries"), 0)


if __name__ == "__main__":
    unittest.main()
