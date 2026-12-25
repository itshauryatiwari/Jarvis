import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import index.database as database
import main


class DatabaseInitializationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp_directory = tempfile.TemporaryDirectory()
        self.database_path = Path(self.temp_directory.name) / "core.db"
        self.database_path_patch = patch.object(
            database, "DATABASE_PATH", self.database_path
        )
        self.core_root_path_patch = patch.object(
            main, "CORE_ROOT", Path(self.temp_directory.name) / "core"
        )
        self.storage_root_patch = patch.object(
            main,
            "CORE_STORAGE_ROOT",
            Path(self.temp_directory.name) / "CoreStorage",
        )
        self.database_path_patch.start()
        self.core_root_path_patch.start()
        self.storage_root_patch.start()

    def tearDown(self):
        self.core_root_path_patch.stop()
        self.storage_root_patch.stop()
        self.database_path_patch.stop()
        self.temp_directory.cleanup()

    def assert_required_schema(self):
        connection = database.get_connection()
        try:
            table_names = {
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
            self.assertTrue(
                {"entries", "projects", "content_search"}.issubset(table_names)
            )

            project_columns = {
                row[1] for row in connection.execute("PRAGMA table_info(projects)")
            }
            self.assertIn("logging_enabled", project_columns)

            fts_columns = [
                row[1]
                for row in connection.execute("PRAGMA table_info(content_search)")
            ]
            self.assertEqual(fts_columns, ["entry_id", "name", "content"])
        finally:
            connection.close()

    async def test_fresh_database_is_created_with_required_schema(self):
        self.assertFalse(self.database_path.exists())

        database.initialize_database()

        self.assertTrue(self.database_path.is_file())
        self.assert_required_schema()

    async def test_existing_data_survives_repeated_initialization(self):
        database.initialize_database()
        connection = database.get_connection()
        try:
            connection.execute(
                "INSERT INTO entries (id, type, name, location) VALUES (?, ?, ?, ?)",
                ("entry_existing", "document", "Preserved Entry", "storage/preserved.md"),
            )
            connection.execute(
                "INSERT INTO projects (id, name, status, created_at) VALUES (?, ?, ?, ?)",
                ("project_existing", "Preserved Project", "active", "2026-10-17T00:00:00"),
            )
            connection.execute(
                "INSERT INTO content_search (entry_id, name, content) VALUES (?, ?, ?)",
                ("entry_existing", "Preserved Entry", "preserved searchable text"),
            )
            connection.commit()
        finally:
            connection.close()

        database.initialize_database()
        database.initialize_database()

        connection = database.get_connection()
        try:
            self.assertEqual(
                connection.execute(
                    "SELECT id, name FROM entries WHERE id = ?", ("entry_existing",)
                ).fetchall(),
                [("entry_existing", "Preserved Entry")],
            )
            self.assertEqual(
                connection.execute(
                    "SELECT id, name FROM projects WHERE id = ?", ("project_existing",)
                ).fetchall(),
                [("project_existing", "Preserved Project")],
            )
            self.assertEqual(
                connection.execute(
                    "SELECT entry_id FROM content_search WHERE content_search MATCH ?",
                    ("preserved",),
                ).fetchall(),
                [("entry_existing",)],
            )
        finally:
            connection.close()

    async def test_existing_projects_migrate_with_logging_disabled(self):
        connection = database.get_connection()
        try:
            connection.execute("""
                CREATE TABLE projects (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
            """)
            connection.execute(
                "INSERT INTO projects (id, name, status, created_at) VALUES (?, ?, ?, ?)",
                ("project_legacy", "Legacy Project", "active", "2026-12-25T00:00:00"),
            )
            connection.commit()
        finally:
            connection.close()

        database.initialize_database()

        connection = database.get_connection()
        try:
            columns = {
                row[1] for row in connection.execute("PRAGMA table_info(projects)")
            }
            self.assertIn("logging_enabled", columns)
            self.assertEqual(
                connection.execute(
                    "SELECT logging_enabled FROM projects WHERE id = ?",
                    ("project_legacy",),
                ).fetchone()[0],
                0,
            )
            connection.execute(
                "INSERT INTO projects (id, name, status, created_at) VALUES (?, ?, ?, ?)",
                ("project_new", "New Project", "active", "2026-12-25T00:00:00"),
            )
            self.assertEqual(
                connection.execute(
                    "SELECT logging_enabled FROM projects WHERE id = ?",
                    ("project_new",),
                ).fetchone()[0],
                0,
            )
        finally:
            connection.close()

    async def test_fastapi_lifespan_initializes_database_on_startup(self):
        self.assertFalse(self.database_path.exists())

        for _ in range(2):
            async with main.app.router.lifespan_context(main.app):
                self.assertTrue(self.database_path.is_file())
                self.assert_required_schema()

    async def test_update_indexed_document_replaces_searchable_content(self):
        database.initialize_database()

        connection = database.get_connection()
        try:
            connection.execute(
                """
                INSERT INTO entries (id, type, name, location)
                VALUES (?, ?, ?, ?)
                """,
                ("project_test", "project", "Test Project", "storage/test.md"),
            )
            connection.execute(
                """
                INSERT INTO content_search (entry_id, name, content)
                VALUES (?, ?, ?)
                """,
                ("project_test", "Test Project", "old searchable phrase"),
            )
            connection.commit()
        finally:
            connection.close()

        database.update_indexed_document(
            "project_test",
            "Test Project",
            "new searchable phrase",
        )

        old_results = database.search_index("old")
        new_results = database.search_index("new")

        self.assertEqual(old_results, [])
        self.assertEqual(len(new_results), 1)
        self.assertEqual(new_results[0][0], "project_test")

if __name__ == "__main__":
    unittest.main()
