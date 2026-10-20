import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import index.database as database


class TaskSchemaTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.database_path_patch = patch.object(
            database,
            "DATABASE_PATH",
            Path(self.temporary_directory.name) / "task-schema.db",
        )
        self.database_path_patch.start()
        database.initialize_database()

    def tearDown(self):
        self.database_path_patch.stop()
        self.temporary_directory.cleanup()

    def test_old_database_migrates_without_losing_existing_tasks(self):
        connection = database.get_connection()
        try:
            connection.execute("PRAGMA foreign_keys = OFF")
            connection.execute("DROP TABLE tasks")
            connection.execute("""
                CREATE TABLE tasks (
                    id TEXT PRIMARY KEY NOT NULL
                        CHECK (length(trim(id)) > 0),
                    project_id TEXT NOT NULL,
                    name TEXT NOT NULL
                        CHECK (length(trim(name)) > 0),
                    description TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'pending'
                        CHECK (status IN (
                            'pending', 'in_progress',
                            'blocked', 'completed'
                        )),
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (project_id)
                        REFERENCES projects(id) ON DELETE RESTRICT
                )
            """)
            connection.execute("""
                INSERT INTO projects (id, name, status, created_at)
                VALUES (?, ?, ?, ?)
            """, (
                "migration_project",
                "Migration Project",
                "active",
                "2026-10-19T00:00:00",
            ))
            connection.execute("""
                INSERT INTO tasks (
                    id, project_id, name, description, status,
                    created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (
                "migration_task",
                "migration_project",
                "Existing task",
                "Must survive migration",
                "in_progress",
                "2026-10-19T10:00:00",
                "2026-10-19T10:30:00",
            ))
            connection.commit()
        finally:
            connection.close()

        database.initialize_database()

        connection = database.get_connection()
        try:
            columns = {
                row[1]
                for row in connection.execute(
                    "PRAGMA table_info(tasks)"
                )
            }
            self.assertIn("parent_task_id", columns)

            task = connection.execute("""
                SELECT id, project_id, name, description, status,
                       parent_task_id
                FROM tasks WHERE id = ?
            """, ("migration_task",)).fetchone()

            self.assertEqual(
                task,
                (
                    "migration_task",
                    "migration_project",
                    "Existing task",
                    "Must survive migration",
                    "in_progress",
                    None,
                ),
            )

            indexes = {
                row[1]
                for row in connection.execute(
                    "PRAGMA index_list(tasks)"
                )
            }
            self.assertIn("idx_tasks_parent_task_id", indexes)
        finally:
            connection.close()

    def test_task_table_has_expected_fields_and_project_index(self):
        connection = database.get_connection()
        try:
            columns = [
                row[1]
                for row in connection.execute("PRAGMA table_info(tasks)")
            ]
            index_names = {
                row[1]
                for row in connection.execute("PRAGMA index_list(tasks)")
            }
            foreign_keys = list(
                connection.execute("PRAGMA foreign_key_list(tasks)")
            )
        finally:
            connection.close()

        self.assertEqual(
            columns,
            [
                "id",
                "project_id",
                "parent_task_id",
                "name",
                "description",
                "status",
                "created_at",
                "updated_at",
            ],
        )
        self.assertIn("idx_tasks_project_id", index_names)
        self.assertIn("idx_tasks_parent_task_id", index_names)

        self.assertEqual(len(foreign_keys), 2)
        foreign_keys_by_column = {row[3]: row for row in foreign_keys}

        project_fk = foreign_keys_by_column["project_id"]
        self.assertEqual(project_fk[2], "projects")
        self.assertEqual(project_fk[4], "id")
        self.assertEqual(project_fk[6].upper(), "RESTRICT")

        parent_fk = foreign_keys_by_column["parent_task_id"]
        self.assertEqual(parent_fk[2], "tasks")
        self.assertEqual(parent_fk[4], "id")
        self.assertEqual(parent_fk[6].upper(), "RESTRICT")

        self.assertEqual(
            database.TASK_STATUSES,
            ("pending", "in_progress", "blocked", "completed"),
        )

    def test_tasks_require_an_existing_project_and_an_allowed_status(self):
        connection = database.get_connection()
        try:
            self.assertEqual(
                connection.execute("PRAGMA foreign_keys").fetchone()[0], 1
            )
            connection.execute(
                """
                INSERT INTO projects (id, name, status, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (
                    "project_tasks",
                    "Task Project",
                    "active",
                    "2026-10-19T00:00:00",
                ),
            )
            connection.execute(
                """
                INSERT INTO tasks
                    (id, project_id, name, description, status,
                     created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "task_stable_001",
                    "project_tasks",
                    "Review schema",
                    "Check project relationship",
                    "in_progress",
                    "2026-10-19T10:00:00",
                    "2026-10-19T10:30:00",
                ),
            )
            connection.commit()

            saved_task = connection.execute(
                "SELECT id, project_id, name, status FROM tasks WHERE id = ?",
                ("task_stable_001",),
            ).fetchone()
            self.assertEqual(
                saved_task,
                (
                    "task_stable_001",
                    "project_tasks",
                    "Review schema",
                    "in_progress",
                ),
            )

            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    """
                    INSERT INTO tasks
                        (id, project_id, name, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        "task_orphan",
                        "project_missing",
                        "Orphan task",
                        "2026-10-19T10:00:00",
                        "2026-10-19T10:00:00",
                    ),
                )

            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    """
                    INSERT INTO tasks
                        (id, project_id, name, status, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        "task_bad_status",
                        "project_tasks",
                        "Invalid status task",
                        "queued",
                        "2026-10-19T10:00:00",
                        "2026-10-19T10:00:00",
                    ),
                )

            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    """
                    INSERT INTO tasks
                        (id, project_id, name, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        "",
                        "project_tasks",
                        "Blank ID task",
                        "2026-10-19T10:00:00",
                        "2026-10-19T10:00:00",
                    ),
                )

            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    """
                    INSERT INTO tasks
                        (id, project_id, name, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        "task_blank_name",
                        "project_tasks",
                        "   ",
                        "2026-10-19T10:00:00",
                        "2026-10-19T10:00:00",
                    ),
                )

            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    "DELETE FROM projects WHERE id = ?", ("project_tasks",)
                )
        finally:
            connection.rollback()
            connection.close()

    def test_reinitialization_preserves_existing_project_and_index_records(self):
        database.create_project_record(
            "project_existing",
            "Existing Project",
            "active",
            "2026-10-18T12:00:00",
        )
        database.add_entry(
            "project_existing",
            "project",
            "Existing Project",
            "storage/projects/Existing_Project/context.md",
        )
        database.index_document(
            "project_existing",
            "Existing Project",
            "existing indexed project content",
        )

        database.initialize_database()
        database.initialize_database()

        connection = database.get_connection()
        try:
            self.assertEqual(
                connection.execute(
                    "SELECT id, name FROM projects WHERE id = ?",
                    ("project_existing",),
                ).fetchall(),
                [("project_existing", "Existing Project")],
            )
            self.assertEqual(
                connection.execute(
                    "SELECT id, name FROM entries WHERE id = ?",
                    ("project_existing",),
                ).fetchall(),
                [("project_existing", "Existing Project")],
            )
            self.assertEqual(
                connection.execute(
                    "SELECT entry_id FROM content_search "
                    "WHERE content_search MATCH ?",
                    ("existing",),
                ).fetchall(),
                [("project_existing",)],
            )
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM tasks"
                ).fetchone()[0],
                0,
            )
        finally:
            connection.close()


if __name__ == "__main__":
    unittest.main()