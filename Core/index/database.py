import sqlite3
import re
from pathlib import Path

from storage_config import DATABASE_PATH, MARKDOWN_DIRECTORY

TASK_STATUSES = ("pending", "in_progress", "blocked", "completed")


class InvalidSearchQuery(ValueError):
    """Raised when an FTS5 MATCH expression has invalid query syntax."""


class AmbiguousEntryNameError(LookupError):
    """Raised when an exact entry name matches more than one indexed entry."""


class RecoveryRequiredError(RuntimeError):
    """Raised when rollback or compensation fails and state needs inspection."""


class TaskProjectNotFoundError(LookupError):
    """Raised when a task references a project that does not exist."""

class TaskParentNotFoundError(LookupError):
    """Raised when a parent task does not exist."""


class TaskParentProjectMismatchError(ValueError):
    """Raised when a parent task belongs to a different project."""

class TaskIdConflictError(ValueError):
    """Raised when a generated task ID is already in use."""


class ProjectLoggingDisabledError(ValueError):
    """Raised when a project log is appended while project logging is disabled."""


class ResourceNotFoundError(LookupError):
    """Raised when a resource ID does not exist for deletion."""


class ResourceTypeMismatchError(LookupError):
    """Raised when a resource ID exists but does not match its requested type."""


class ResourceRelationshipError(ValueError):
    """Raised when deletion would leave an invalid resource relationship."""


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
                created_at TEXT NOT NULL,
                logging_enabled INTEGER NOT NULL DEFAULT 0
                    CHECK (logging_enabled IN (0, 1))
            )
        """)

        project_columns = {
            row[1]
            for row in connection.execute("PRAGMA table_info(projects)").fetchall()
        }
        if "logging_enabled" not in project_columns:
            connection.execute("""
                ALTER TABLE projects
                ADD COLUMN logging_enabled INTEGER NOT NULL DEFAULT 0
                    CHECK (logging_enabled IN (0, 1))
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
        _replace_indexed_content(connection, entry_id, name, content)
        connection.commit()

    except BaseException as operation_error:
        _rollback_or_raise(connection, operation_error)
        raise

    finally:
        connection.close()


def _replace_indexed_content(connection, entry_id, name, content):
    existing = connection.execute(
        "SELECT 1 FROM entries WHERE id = ?",
        (entry_id,),
    ).fetchone()
    if existing is None:
        raise ValueError("Document is not registered in the Core Index")

    connection.execute(
        "DELETE FROM content_search WHERE entry_id = ?",
        (entry_id,),
    )
    connection.execute(
        """
        INSERT INTO content_search (entry_id, name, content)
        VALUES (?, ?, ?)
        """,
        (entry_id, name, content),
    )


def update_indexed_document_with_markdown(
    entry_id,
    name,
    content,
    write_markdown,
):
    """Serialize a canonical Markdown write and its FTS update in one DB lock."""
    connection = get_connection()

    try:
        connection.execute("BEGIN IMMEDIATE")
        existing = connection.execute(
            "SELECT 1 FROM entries WHERE id = ?",
            (entry_id,),
        ).fetchone()
        if existing is None:
            raise ValueError("Document is not registered in the Core Index")

        previous_content = write_markdown()
        indexed_content = content(previous_content) if callable(content) else content
        _replace_indexed_content(connection, entry_id, name, indexed_content)
        connection.commit()
        return previous_content

    except BaseException as operation_error:
        _rollback_or_raise(connection, operation_error)
        raise

    finally:
        connection.close()


def _rollback_or_raise(connection, operation_error):
    try:
        connection.rollback()
    except Exception as rollback_error:
        raise RecoveryRequiredError(
            "Database operation failed and transaction rollback failed; "
            "recovery is required"
        ) from rollback_error


def set_project_logging_enabled(project_id, enabled):
    if not isinstance(enabled, bool):
        raise ValueError("Project logging setting must be a boolean")

    connection = get_connection()
    try:
        connection.execute("BEGIN IMMEDIATE")
        cursor = connection.execute(
            "UPDATE projects SET logging_enabled = ? WHERE id = ?",
            (int(enabled), project_id),
        )
        if cursor.rowcount == 0:
            try:
                connection.rollback()
            except Exception as rollback_error:
                raise RecoveryRequiredError(
                    "Database operation failed and transaction rollback failed; "
                    "recovery is required"
                ) from rollback_error
            return None
        connection.commit()
        return enabled
    except Exception as operation_error:
        _rollback_or_raise(connection, operation_error)
        raise
    finally:
        connection.close()


def append_indexed_log(
    entry_id,
    entry_type,
    name,
    location,
    project_id,
    append_markdown,
):
    """Append Markdown while holding a DB write transaction and sync its index."""
    connection = get_connection()
    try:
        connection.execute("BEGIN IMMEDIATE")

        if project_id is not None:
            project = connection.execute(
                "SELECT logging_enabled FROM projects WHERE id = ?",
                (project_id,),
            ).fetchone()
            if project is None:
                raise LookupError("Project not found")
            if not project[0]:
                raise ProjectLoggingDisabledError("Project logging is disabled")

        existing = connection.execute(
            "SELECT type, name, location FROM entries WHERE id = ?",
            (entry_id,),
        ).fetchone()
        if existing is None:
            connection.execute(
                """
                INSERT INTO entries (id, type, name, location, parent_id, metadata)
                VALUES (?, ?, ?, ?, NULL, NULL)
                """,
                (entry_id, entry_type, name, location),
            )
        elif existing != (entry_type, name, location):
            raise sqlite3.IntegrityError("Daily log index identity conflicts")

        content = append_markdown()
        connection.execute("DELETE FROM content_search WHERE entry_id = ?", (entry_id,))
        connection.execute(
            "INSERT INTO content_search (entry_id, name, content) VALUES (?, ?, ?)",
            (entry_id, name, content),
        )
        connection.commit()
        return content
    except Exception as operation_error:
        _rollback_or_raise(connection, operation_error)
        raise
    finally:
        connection.close()


def create_handoff_record(handoff_id, name, location, content):
    """Register a handoff and its searchable content atomically."""
    connection = get_connection()
    try:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            """
            INSERT INTO entries (id, type, name, location, parent_id, metadata)
            VALUES (?, 'handoff', ?, ?, NULL, NULL)
            """,
            (handoff_id, name, location),
        )
        connection.execute(
            "INSERT INTO content_search (entry_id, name, content) VALUES (?, ?, ?)",
            (handoff_id, name, content),
        )
        connection.commit()
    except Exception as operation_error:
        _rollback_or_raise(connection, operation_error)
        raise
    finally:
        connection.close()


def _execute_search(query):
    connection = get_connection()
    fts_query = query
    bare_hyphenated_term = query.strip()
    if re.fullmatch(r"[\w]+(?:-[\w]+)+", bare_hyphenated_term):
        # A bare hyphen is punctuation in indexed Markdown, but unquoted FTS5
        # treats it as query syntax (and can misread the suffix as a column).
        # Quoting only this simple form preserves the existing advanced FTS API.
        fts_query = f'"{bare_hyphenated_term}"'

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
            (fts_query,)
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
        LIMIT 2
        """,
        (name,)
    ).fetchall()

    connection.close()

    if len(result) > 1:
        raise AmbiguousEntryNameError(name)
    return result[0] if result else None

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
    except BaseException as operation_error:
        _rollback_or_raise(connection, operation_error)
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
    except BaseException as operation_error:
        _rollback_or_raise(connection, operation_error)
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

    except BaseException as operation_error:
        _rollback_or_raise(connection, operation_error)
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


def get_children(parent_id):
    connection = get_connection()
    try:
        return connection.execute(
            "SELECT id, type, name, location, parent_id, metadata "
            "FROM entries WHERE parent_id = ? ORDER BY name, id",
            (parent_id,),
        ).fetchall()
    finally:
        connection.close()


def _entry_descendants(entries, root_id):
    children_by_parent = {}
    for entry in entries:
        children_by_parent.setdefault(entry[4], []).append(entry[0])

    descendants = set()
    pending = [root_id]
    while pending:
        current_id = pending.pop()
        if current_id in descendants:
            continue
        descendants.add(current_id)
        pending.extend(children_by_parent.get(current_id, ()))
    return descendants


def _task_deletion_order(task_rows, roots, required_project_id=None):
    tasks_by_id = {row[0]: row for row in task_rows}
    children_by_parent = {}
    for row in task_rows:
        children_by_parent.setdefault(row[2], []).append(row[0])

    selected = set()
    active = set()
    ordered = []

    def visit(task_id):
        if task_id in active:
            raise ResourceRelationshipError(
                "Task hierarchy contains a cycle and cannot be deleted safely"
            )
        if task_id in selected:
            return
        row = tasks_by_id.get(task_id)
        if row is None:
            return
        if required_project_id is not None and row[1] != required_project_id:
            raise ResourceRelationshipError(
                "Task hierarchy crosses a project boundary"
            )

        active.add(task_id)
        for child_id in children_by_parent.get(task_id, ()):
            visit(child_id)
        active.remove(task_id)
        selected.add(task_id)
        ordered.append(task_id)

    for root_id in roots:
        visit(root_id)
    return ordered


def delete_resource_records(resource_type, resource_id, stage_storage):
    """Delete indexed/database records while staged Markdown can be restored."""
    supported_entry_types = {
        "document",
        "folder",
        "handoff",
        "daily_log",
        "project_daily_log",
        "project",
    }
    if resource_type not in supported_entry_types | {"task"}:
        raise ResourceTypeMismatchError(resource_type)

    connection = get_connection()
    staged_storage = None
    try:
        connection.execute("BEGIN IMMEDIATE")

        all_entries = connection.execute(
            "SELECT id, type, name, location, parent_id, metadata FROM entries"
        ).fetchall()
        all_tasks = connection.execute(
            "SELECT id, project_id, parent_task_id FROM tasks"
        ).fetchall()
        project_record = None
        root_entry = None
        entry_ids = set()
        task_ids = []

        if resource_type == "task":
            task_by_id = {row[0]: row for row in all_tasks}
            task = task_by_id.get(resource_id)
            if task is None:
                raise ResourceNotFoundError(resource_id)
            task_ids = _task_deletion_order(
                all_tasks,
                [resource_id],
                required_project_id=task[1],
            )
        else:
            entry_by_id = {row[0]: row for row in all_entries}
            root_entry = entry_by_id.get(resource_id)
            if root_entry is None:
                raise ResourceNotFoundError(resource_id)
            if root_entry[1] != resource_type:
                raise ResourceTypeMismatchError(resource_type)

            if resource_type == "project":
                project_record = connection.execute(
                    "SELECT id FROM projects WHERE id = ?",
                    (resource_id,),
                ).fetchone()
                if project_record is None:
                    raise ResourceRelationshipError(
                        "Project index and project record are inconsistent"
                    )
                entry_ids = _entry_descendants(all_entries, resource_id)
                global_log_ids = {
                    row[0] for row in all_entries if row[1] == "daily_log"
                }
                entry_ids.difference_update(global_log_ids)
                log_prefix = f"project_daily_log_{resource_id}_"
                entry_ids.update(
                    row[0]
                    for row in all_entries
                    if row[1] == "project_daily_log" and row[0].startswith(log_prefix)
                )
                project_task_ids = [
                    row[0] for row in all_tasks if row[1] == resource_id
                ]
                project_task_id_set = set(project_task_ids)
                cross_project_children = [
                    row[0]
                    for row in all_tasks
                    if row[2] in project_task_id_set and row[1] != resource_id
                ]
                if cross_project_children:
                    raise ResourceRelationshipError(
                        "Project tasks are referenced by tasks in another project"
                    )
                task_ids = _task_deletion_order(
                    all_tasks,
                    project_task_ids,
                    required_project_id=resource_id,
                )
            elif resource_type == "folder":
                entry_ids = _entry_descendants(all_entries, resource_id)
                if any(
                    row[0] in entry_ids and row[1] not in {"folder", "document"}
                    for row in all_entries
                ):
                    raise ResourceRelationshipError(
                        "Folder contains a resource that cannot be deleted recursively"
                    )
            else:
                if any(row[4] == resource_id for row in all_entries):
                    raise ResourceRelationshipError(
                        "Resource has child entries and cannot be deleted individually"
                    )
                entry_ids = {resource_id}

        plan = {
            "resource_type": resource_type,
            "resource_id": resource_id,
            "root_entry": root_entry,
            "project_record": project_record,
            "entries": all_entries,
            "entry_ids": entry_ids,
            "task_ids": task_ids,
        }
        staged_storage = stage_storage(plan)
        entry_ids.update(staged_storage.entry_ids)
        if resource_type == "project" and any(
            row[1] == "daily_log" and row[4] in entry_ids for row in all_entries
        ):
            raise ResourceRelationshipError(
                "Global daily-log records reference project resources"
            )

        for task_id in task_ids:
            connection.execute("DELETE FROM tasks WHERE id = ?", (task_id,))

        for entry_id in entry_ids:
            connection.execute(
                "DELETE FROM content_search WHERE entry_id = ?",
                (entry_id,),
            )
            connection.execute("DELETE FROM entries WHERE id = ?", (entry_id,))

        if resource_type == "project":
            connection.execute("DELETE FROM projects WHERE id = ?", (resource_id,))

        connection.commit()
    except BaseException as operation_error:
        rollback_error = None
        try:
            connection.rollback()
        except Exception as exc:
            rollback_error = exc

        restore_error = None
        if staged_storage is not None:
            try:
                staged_storage.restore()
            except Exception as exc:
                restore_error = exc

        if rollback_error is not None or restore_error is not None:
            cause = rollback_error or restore_error
            raise RecoveryRequiredError(
                "Resource deletion failed and database or filesystem rollback was "
                "incomplete; recovery is required"
            ) from cause
        raise
    finally:
        connection.close()

    if staged_storage is not None:
        try:
            staged_storage.finalize()
        except Exception as cleanup_error:
            raise RecoveryRequiredError(
                "Database deletion committed but staged storage cleanup failed; "
                "recovery is required"
            ) from cleanup_error

    return {"resource_type": resource_type, "resource_id": resource_id}


def create_resource_record(entry_id, entry_type, name, location, parent_id, content):
    """Register a generic folder or Markdown resource and its searchable content."""
    if entry_type not in ("folder", "document"):
        raise ValueError("Unsupported generic resource type")
    connection = get_connection()
    try:
        connection.execute("BEGIN IMMEDIATE")
        if parent_id is not None:
            parent = connection.execute(
                "SELECT type FROM entries WHERE id = ?", (parent_id,)
            ).fetchone()
            if parent is None or parent[0] != "folder":
                raise ResourceNotFoundError(parent_id)
        duplicate = connection.execute(
            "SELECT 1 FROM entries WHERE parent_id IS ? AND name = ?",
            (parent_id, name),
        ).fetchone()
        if duplicate:
            raise ResourceRelationshipError("A resource with this name already exists")
        connection.execute(
            "INSERT INTO entries (id, type, name, location, parent_id, metadata) "
            "VALUES (?, ?, ?, ?, ?, NULL)",
            (entry_id, entry_type, name, location, parent_id),
        )
        connection.execute(
            "INSERT INTO content_search (entry_id, name, content) VALUES (?, ?, ?)",
            (entry_id, name, content or ""),
        )
        connection.commit()
    except BaseException as operation_error:
        _rollback_or_raise(connection, operation_error)
        raise
    finally:
        connection.close()


def rename_or_move_resource_record(
    resource_id, new_name, new_location, new_parent_id, move_filesystem
):
    """Update resource identity metadata atomically with a filesystem relocation."""
    connection = get_connection()
    try:
        connection.execute("BEGIN IMMEDIATE")
        rows = connection.execute(
            "SELECT id, type, name, location, parent_id FROM entries"
        ).fetchall()
        by_id = {row[0]: row for row in rows}
        root = by_id.get(resource_id)
        if root is None or root[1] not in ("folder", "document"):
            raise ResourceNotFoundError(resource_id)
        if new_parent_id is not None:
            parent = by_id.get(new_parent_id)
            if parent is None or parent[1] != "folder":
                raise ResourceNotFoundError(new_parent_id)
        children_by_parent = {}
        for row in rows:
            children_by_parent.setdefault(row[4], []).append(row[0])
        descendants = set()
        pending = [resource_id]
        while pending:
            current = pending.pop()
            if current in descendants:
                continue
            descendants.add(current)
            pending.extend(children_by_parent.get(current, ()))
        if new_parent_id in descendants:
            raise ResourceRelationshipError("A folder cannot be moved into itself or a descendant")
        if connection.execute(
            "SELECT 1 FROM entries WHERE parent_id IS ? AND name = ? AND id != ?",
            (new_parent_id, new_name, resource_id),
        ).fetchone():
            raise ResourceRelationshipError("A resource with this name already exists")

        old_location = root[3].replace("\\", "/").rstrip("/")
        new_location = new_location.replace("\\", "/").rstrip("/")
        for entry_id in descendants - {resource_id}:
            child_location = by_id[entry_id][3].replace("\\", "/")
            if not child_location.startswith(old_location + "/"):
                raise ResourceRelationshipError(
                    "An indexed folder descendant points outside its parent storage"
                )
        move_filesystem()
        for entry_id in descendants:
            row = by_id[entry_id]
            old_child = row[3].replace("\\", "/")
            suffix = old_child[len(old_location):]
            updated_location = new_location + suffix
            updated_name = new_name if entry_id == resource_id else row[2]
            updated_parent = new_parent_id if entry_id == resource_id else row[4]
            connection.execute(
                "UPDATE entries SET name = ?, location = ?, parent_id = ? WHERE id = ?",
                (updated_name, updated_location, updated_parent, entry_id),
            )
            connection.execute(
                "UPDATE content_search SET name = ? WHERE entry_id = ?",
                (updated_name, entry_id),
            )
        connection.commit()
    except BaseException as operation_error:
        _rollback_or_raise(connection, operation_error)
        raise
    finally:
        connection.close()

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
