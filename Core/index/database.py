import sqlite3
from pathlib import Path


DATABASE_PATH = Path(__file__).parent / "core.db"


class InvalidSearchQuery(ValueError):
    """Raised when an FTS5 MATCH expression has invalid query syntax."""


def get_connection():
    return sqlite3.connect(DATABASE_PATH)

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
            CREATE VIRTUAL TABLE IF NOT EXISTS content_search
            USING fts5(
                entry_id UNINDEXED,
                name,
                content
            )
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

    test_file = Path(__file__).parent.parent / "storage" / "markdown" / "test.md"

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
