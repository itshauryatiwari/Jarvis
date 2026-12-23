import sqlite3
from pathlib import Path

from storage_config import DATABASE_PATH, MARKDOWN_DIRECTORY

TASK_STATUSES = ("pending", "in_progress", "blocked", "completed")


class InvalidSearchQuery(ValueError):
    """Raised when an FTS5 MATCH expression has invalid query syntax."""


class TaskProjectNotFoundError(LookupError):
    """Raised when a task references a project that does not exist."""

class TaskParentNotFoundError(LookupError):
    """Raised when a parent task does not exist."""


class TaskParentProjectMismatchError(ValueError):
    """Raised when a parent task belongs to a different project."""

class TaskIdConflictError(ValueError):
    """Raised when a generated task ID is already in use."""


def get_connection():
    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DATABASE_PATH)
    connection.execute("PRAGMA foreign_keys = ON")
    return connection

def initialize_database():
    connection = get_connection()

    try:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS entries (
                id TEXT PRIMARY KEY,
                type TEXT NOT NULL,
                name TEXT NOT NULL,
                location TEXT NOT NULL,
                parent_id TEXT,
                metadata TEXT
            )
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS projects (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS tasks (
                id TEXT PRIMARY KEY NOT NULL CHECK (length(trim(id)) > 0),
                project_id TEXT NOT NULL,
                parent_task_id TEXT DEFAULT NULL,
                name TEXT NOT NULL CHECK (length(trim(name)) > 0),
                description TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'in_progress', 'blocked', 'completed')),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE RESTRICT,
                FOREIGN KEY (parent_task_id) REFERENCES tasks(id) ON DELETE RESTRICT
            )
        """)

        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_tasks_project_id
            ON tasks(project_id)
        """)

        connection.execute("""
            CREATE VIRTUAL TABLE IF NOT EXISTS content_search
            USING fts5(
                entry_id UNINDEXED,
                name,
                content
            )
        """)
                # Safely migrate existing databases to support nested tasks.
        task_columns = {
            row[1]
            for row in connection.execute("PRAGMA table_info(tasks)").fetchall()
        }

        if "parent_task_id" not in task_columns:
            connection.execute("""
                ALTER TABLE tasks
                ADD COLUMN parent_task_id TEXT
                    REFERENCES tasks(id) ON DELETE RESTRICT
            """)

        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_tasks_parent_task_id
            ON tasks(parent_task_id)
        """)
        connection.commit()
    finally:
        connection.close()

def add_entry(
    entry_id,
    entry_type,
    name,
    location,
    parent_id=None,
    metadata=None
):
    connection = get_connection()

    connection.execute(
        """
        INSERT OR REPLACE INTO entries
        (id, type, name, location, parent_id, metadata)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            entry_id,
            entry_type,
            name,
            location,
            parent_id,
            metadata
        )
    )

    connection.commit()
    connection.close()


def index_document(entry_id, name, content):
    connection = get_connection()

    connection.execute(
        "DELETE FROM content_search WHERE entry_id = ?",
        (entry_id,)
    )

    connection.execute(
        """
        INSERT INTO content_search
        (entry_id, name, content)
        VALUES (?, ?, ?)
        """,
        (entry_id, name, content)
    )

    connection.commit()
    connection.close()

def update_indexed_document(entry_id, name, content):
    connection = get_connection()

    try:
        connection.execute("BEGIN IMMEDIATE")

        existing = connection.execute(
            "SELECT 1 FROM entries WHERE id = ?",
            (entry_id,)
        ).fetchone()

        if existing is None:
            raise ValueError("Document is not registered in the Core Index")

        connection.execute(
            "DELETE FROM content_search WHERE entry_id = ?",
            (entry_id,)
        )

        connection.execute(
            """
            INSERT INTO content_search (entry_id, name, content)
            VALUES (?, ?, ?)
            """,
            (entry_id, name, content)
        )

        connection.commit()

    except BaseException:
        connection.rollback()
        raise

    finally:
        connection.close()

def _execute_search(query):
    connection = get_connection()

    try:
        return connection.execute(
            """
            SELECT
                entries.id,
                entries.type,
                entries.name,
                entries.location,
                entries.parent_id,
                entries.metadata
            FROM content_search
            JOIN entries
                ON content_search.entry_id = entries.id
            WHERE content_search MATCH ?
            """,
            (query,)
        ).fetchall()
    except sqlite3.OperationalError as exc:
        error_message = str(exc).lower()
        if (
            error_message.startswith("fts5: syntax error")
            or error_message in ("fts5: unterminated string", "unterminated string")
        ):
            raise InvalidSearchQuery("Invalid FTS5 search query") from exc
        raise
    finally:
        connection.close()


def search_entries(query):
    return _execute_search(query)


def get_entry(entry_id):
    connection = get_connection()

    result = connection.execute(
        """
        SELECT id, type, name, location, parent_id, metadata
        FROM entries
        WHERE id = ?
        """,
        (entry_id,)
    ).fetchone()

    connection.close()

    return result

def search_index(query):
    return _execute_search(query)

def find_entry_by_name(name):
    connection = get_connection()

    result = connection.execute(
        """
        SELECT id, type, name, location
        FROM entries
        WHERE name = ?
        """,
        (name,)
    ).fetchone()

    connection.close()

    return result

def create_project_record(project_id, name, status, created_at):
    connection = get_connection()

    connection.execute(
        """
        INSERT INTO projects
        (id, name, status, created_at)
        VALUES (?, ?, ?, ?)
        """,
        (project_id, name, status, created_at)
    )

    connection.commit()
    connection.close()


def create_project_bundle(project_id, name, status, created_at, location, content):
    connection = get_connection()

    try:
        connection.execute("BEGIN IMMEDIATE")

        existing_queries = (
            "SELECT 1 FROM projects WHERE id = ? LIMIT 1",
            "SELECT 1 FROM entries WHERE id = ? LIMIT 1",
            "SELECT 1 FROM content_search WHERE entry_id = ? LIMIT 1",
        )
        if any(
            connection.execute(query, (project_id,)).fetchone() is not None
            for query in existing_queries
        ):
            raise sqlite3.IntegrityError("Project ID is already in use")

        connection.execute(
            """
            INSERT INTO projects (id, name, status, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (project_id, name, status, created_at),
        )
        connection.execute(
            """
            INSERT INTO entries
                (id, type, name, location, parent_id, metadata)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (project_id, "project", name, location, None, None),
        )
        connection.execute(
            """
            INSERT INTO content_search (entry_id, name, content)
            VALUES (?, ?, ?)
            """,
            (project_id, name, content),
        )
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    finally:
        connection.close()


def create_task_record(
    task_id,
    project_id,
    name,
    description,
    created_at,
    updated_at,
    parent_task_id=None,
):
    connection = get_connection()

    try:
        connection.execute("BEGIN IMMEDIATE")

        project_exists = connection.execute(
            "SELECT 1 FROM projects WHERE id = ?",
            (project_id,),
        ).fetchone()
        if project_exists is None:
            raise TaskProjectNotFoundError(project_id)
        if parent_task_id is not None:
            parent_task = connection.execute(
                "SELECT project_id FROM tasks WHERE id = ?",
                (parent_task_id,),
            ).fetchone()

            if parent_task is None:
                raise TaskParentNotFoundError(parent_task_id)

            if parent_task[0] != project_id:
                raise TaskParentProjectMismatchError(parent_task_id)
        task_id_exists = connection.execute(
            "SELECT 1 FROM tasks WHERE id = ?",
            (task_id,),
        ).fetchone()
        if task_id_exists is not None:
            raise TaskIdConflictError(task_id)

        connection.execute(
            """
            INSERT INTO tasks
                (id, project_id, parent_task_id, name, description, status, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, 'pending', ?, ?)
            """,
            (
                task_id,
                project_id,
                parent_task_id,
                name,
                description,
                created_at,
                updated_at,
            ),
        )
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    finally:
        connection.close()


def get_tasks_for_project(project_id):
    connection = get_connection()

    try:
        connection.execute("BEGIN")

        project_exists = connection.execute(
            "SELECT 1 FROM projects WHERE id = ?",
            (project_id,),
        ).fetchone()
        if project_exists is None:
            return None

        return connection.execute(
            """
            SELECT id, project_id, name, description, status, created_at, updated_at, parent_task_id
            FROM tasks
            WHERE project_id = ?
            ORDER BY created_at, id
            """,
            (project_id,),
        ).fetchall()
    finally:
        connection.close()


def update_task_status_record(task_id, status, updated_at):
    if not isinstance(status, str) or status not in TASK_STATUSES:
        raise ValueError("Invalid task status")

    connection = get_connection()

    try:
        connection.execute("BEGIN IMMEDIATE")

        task_exists = connection.execute(
            "SELECT 1 FROM tasks WHERE id = ?",
            (task_id,),
        ).fetchone()
        if task_exists is None:
            return None

        connection.execute(
            "UPDATE tasks SET status = ?, updated_at = ? WHERE id = ?",
            (status, updated_at, task_id),
        )

        updated_task = connection.execute(
            """
            SELECT
                id, project_id, name, description, status,
                created_at, updated_at, parent_task_id
            FROM tasks
            WHERE id = ?
            """,
            (task_id,),
        ).fetchone()

        connection.commit()
        return updated_task

    except BaseException:
        connection.rollback()
        raise
    finally:
        connection.close()

def get_project(project_id):
    connection = get_connection()

    result = connection.execute(
        """
        SELECT id, name, status, created_at
        FROM projects
        WHERE id = ?
        """,
        (project_id,)
    ).fetchone()

    connection.close()

    return result

if __name__ == "__main__":
    initialize_database()

    add_entry(
        entry_id="doc_test_001",
        entry_type="document",
        name="Test Document",
        location="storage/markdown/test.md"
    )

    test_file = MARKDOWN_DIRECTORY / "test.md"

    content = test_file.read_text(encoding="utf-8")

    index_document(
        entry_id="doc_test_001",
        name="Test Document",
        content=content
    )

    results = search_entries("first")

    print("Search results:")

    for result in results:
        print(result)

    print("Index initialized and test document registered.")
