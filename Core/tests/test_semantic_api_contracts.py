import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import quote, unquote, urlsplit

import index.database as database
import main


async def asgi_request(method, url, body=None):
    parsed_url = urlsplit(url)
    request_body = b"" if body is None else json.dumps(body).encode("utf-8")
    request_events = [
        {
            "type": "http.request",
            "body": request_body,
            "more_body": False,
        }
    ]
    sent_events = []

    async def receive():
        if request_events:
            return request_events.pop(0)
        return {"type": "http.disconnect"}

    async def send(event):
        sent_events.append(event)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method.upper(),
        "scheme": "http",
        "path": unquote(parsed_url.path),
        "raw_path": parsed_url.path.encode("ascii"),
        "query_string": parsed_url.query.encode("ascii"),
        "root_path": "",
        "headers": [
            (b"host", b"testserver"),
            (b"accept", b"application/json"),
            (b"content-type", b"application/json"),
        ],
        "server": ("testserver", 80),
        "client": ("testclient", 12345),
    }
    await main.app(scope, receive, send)

    response_start = next(
        event for event in sent_events if event["type"] == "http.response.start"
    )
    response_content = b"".join(
        event.get("body", b"")
        for event in sent_events
        if event["type"] == "http.response.body"
    )
    response_json = json.loads(response_content) if response_content else None
    return response_start["status"], response_json


class SemanticApiContractTests(unittest.IsolatedAsyncioTestCase):
    async def test_ten_semantic_commands_return_contract_response_shapes(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            temporary_root = Path(temporary_directory)
            isolated_storage = temporary_root / "CoreStorage"
            with patch.object(
                database, "DATABASE_PATH", temporary_root / "index" / "core.db"
            ), patch.object(main, "CORE_STORAGE_ROOT", isolated_storage):
                async with main.app.router.lifespan_context(main.app):
                    status, project = await asgi_request(
                        "POST",
                        "/projects?name=Milestone%202%20Contract",
                    )
                    self.assertEqual(status, 200)
                    self.assertEqual(
                        set(project), {"id", "type", "name", "location"}
                    )

                    project_id = project["id"]
                    status, project_context = await asgi_request(
                        "GET", f"/projects/{project_id}/context"
                    )
                    self.assertEqual(status, 200)
                    self.assertEqual(
                        set(project_context),
                        {"id", "type", "name", "location", "content"},
                    )
                    self.assertEqual(project_context["type"], "project")

                    status, updated_context = await asgi_request(
                        "PUT",
                        f"/projects/{project_id}/context",
                        {"content": "# Updated\n\nsemanticcontractmarker"},
                    )
                    self.assertEqual(status, 200)
                    self.assertEqual(
                        set(updated_context),
                        {"id", "type", "name", "location", "content"},
                    )

                    status, task = await asgi_request(
                        "POST",
                        f"/projects/{project_id}/tasks",
                        {"name": "Contract task", "description": "test"},
                    )
                    self.assertEqual(status, 200)
                    task_keys = {
                        "id",
                        "project_id",
                        "name",
                        "description",
                        "status",
                        "created_at",
                        "updated_at",
                        "parent_task_id",
                        "level",
                    }
                    self.assertEqual(set(task), task_keys)
                    self.assertEqual(task["status"], "pending")

                    status, updated_task = await asgi_request(
                        "PUT",
                        f"/tasks/{task['id']}/status",
                        {"status": "in_progress"},
                    )
                    self.assertEqual(status, 200)
                    self.assertEqual(set(updated_task), task_keys)
                    self.assertEqual(updated_task["status"], "in_progress")

                    status, log = await asgi_request(
                        "POST", "/logs", {"entry": "Contract log"}
                    )
                    self.assertEqual(status, 200)
                    self.assertEqual(
                        set(log),
                        {"id", "type", "name", "location", "timestamp", "content"},
                    )

                    status, handoff = await asgi_request(
                        "POST",
                        "/handoffs",
                        {"title": "Contract handoff", "content": "handoff body"},
                    )
                    self.assertEqual(status, 200)
                    self.assertEqual(
                        set(handoff), {"id", "type", "name", "location"}
                    )

                    status, document = await asgi_request(
                        "GET", f"/read/{handoff['id']}"
                    )
                    self.assertEqual(status, 200)
                    self.assertEqual(
                        set(document), {"id", "type", "name", "location", "content"}
                    )

                    status, deleted = await asgi_request(
                        "DELETE",
                        "/resources",
                        {"resource_type": "handoff", "resource_id": handoff["id"]},
                    )
                    self.assertEqual(status, 200)
                    self.assertEqual(
                        deleted,
                        {"resource_type": "handoff", "resource_id": handoff["id"]},
                    )
                    self.assertIsNone(database.get_entry(handoff["id"]))

                    status, search = await asgi_request(
                        "GET", "/search/semanticcontractmarker"
                    )
                    self.assertEqual(status, 200)
                    self.assertEqual(set(search), {"query", "results"})
                    self.assertTrue(search["results"])
                    self.assertEqual(
                        set(search["results"][0]),
                        {"id", "type", "name", "location", "parent_id", "metadata"},
                    )

    async def test_read_project_missing_and_non_project_ids_return_404(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            temporary_root = Path(temporary_directory)
            with patch.object(
                database, "DATABASE_PATH", temporary_root / "index" / "core.db"
            ), patch.object(
                main, "CORE_STORAGE_ROOT", temporary_root / "CoreStorage"
            ):
                async with main.app.router.lifespan_context(main.app):
                    database.add_entry(
                        "document_not_project",
                        "document",
                        "Not a project",
                        "storage/markdown/not-project.md",
                    )

                    for project_id in ("missing_project", "document_not_project"):
                        with self.subTest(project_id=project_id):
                            status, body = await asgi_request(
                                "GET", f"/projects/{project_id}/context"
                            )
                            self.assertEqual(status, 404)
                            self.assertEqual(
                                body, {"detail": "Project not found in Core Index"}
                            )

    async def test_read_project_missing_markdown_returns_404(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            temporary_root = Path(temporary_directory)
            with patch.object(
                database, "DATABASE_PATH", temporary_root / "index" / "core.db"
            ), patch.object(
                main, "CORE_STORAGE_ROOT", temporary_root / "CoreStorage"
            ):
                async with main.app.router.lifespan_context(main.app):
                    database.add_entry(
                        "project_missing_markdown",
                        "project",
                        "Missing Markdown",
                        "storage/projects/missing/context.md",
                    )
                    status, body = await asgi_request(
                        "GET", "/projects/project_missing_markdown/context"
                    )
                    self.assertEqual(status, 404)
                    self.assertEqual(
                        body,
                        {
                            "detail": "Document exists in Index but could not be found in storage"
                        },
                    )

    async def test_read_project_forbidden_path_returns_403(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            temporary_root = Path(temporary_directory)
            isolated_storage = temporary_root / "CoreStorage"
            outside_path = temporary_root / "outside.md"
            with patch.object(
                database, "DATABASE_PATH", temporary_root / "index" / "core.db"
            ), patch.object(main, "CORE_STORAGE_ROOT", isolated_storage):
                async with main.app.router.lifespan_context(main.app):
                    database.add_entry(
                        "project_forbidden_path",
                        "project",
                        "Forbidden Path",
                        str(outside_path),
                    )
                    status, body = await asgi_request(
                        "GET", "/projects/project_forbidden_path/context"
                    )
                    self.assertEqual(status, 403)
                    self.assertEqual(
                        body, {"detail": "Access to this document path is forbidden"}
                    )

    async def test_delete_resource_rollback_failure_returns_recovery_required(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            temporary_root = Path(temporary_directory)
            isolated_storage = temporary_root / "CoreStorage"
            with patch.object(
                database, "DATABASE_PATH", temporary_root / "index" / "core.db"
            ), patch.object(main, "CORE_STORAGE_ROOT", isolated_storage):
                async with main.app.router.lifespan_context(main.app):
                    markdown_path = isolated_storage / "storage" / "markdown" / "delete.md"
                    markdown_path.parent.mkdir(parents=True, exist_ok=True)
                    markdown_path.write_text("preserve on recovery", encoding="utf-8")
                    database.add_entry(
                        "recovery_document",
                        "document",
                        "Recovery document",
                        "storage/markdown/delete.md",
                    )
                    database.index_document(
                        "recovery_document",
                        "Recovery document",
                        "preserve on recovery",
                    )

                    original_get_connection = database.get_connection

                    class CommitAndRollbackFailingConnection:
                        def __init__(self, connection):
                            self.connection = connection

                        def __getattr__(self, name):
                            return getattr(self.connection, name)

                        def commit(self):
                            raise sqlite3.OperationalError("simulated commit failure")

                        def rollback(self):
                            raise sqlite3.OperationalError("simulated rollback failure")

                    with patch.object(
                        database,
                        "get_connection",
                        side_effect=lambda: CommitAndRollbackFailingConnection(
                            original_get_connection()
                        ),
                    ):
                        status, body = await asgi_request(
                            "DELETE",
                            "/resources",
                            {
                                "resource_type": "document",
                                "resource_id": "recovery_document",
                            },
                        )

                    self.assertEqual(status, 500)
                    self.assertTrue(body["detail"].startswith("Recovery required:"))
                    self.assertTrue(markdown_path.is_file())
                    self.assertEqual(
                        markdown_path.read_text(encoding="utf-8"),
                        "preserve on recovery",
                    )

    async def test_semantic_command_errors_keep_http_contracts(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            temporary_root = Path(temporary_directory)
            isolated_storage = temporary_root / "CoreStorage"
            outside_file = temporary_root / "outside.md"
            outside_file.write_text("outside content", encoding="utf-8")
            with patch.object(
                database, "DATABASE_PATH", temporary_root / "index" / "core.db"
            ), patch.object(main, "CORE_STORAGE_ROOT", isolated_storage):
                async with main.app.router.lifespan_context(main.app):
                    status, project = await asgi_request(
                        "POST", "/projects?name=Error%20Contracts"
                    )
                    self.assertEqual(status, 200)
                    project_id = project["id"]

                    # Search, project-context update, and project creation validation.
                    status, body = await asgi_request("GET", "/search/%22")
                    self.assertEqual(status, 400)
                    self.assertEqual(
                        body, {"detail": "Invalid search query syntax"}
                    )

                    status, body = await asgi_request(
                        "PUT",
                        f"/projects/{project_id}/context",
                        {"content": "  "},
                    )
                    self.assertEqual(status, 400)
                    self.assertEqual(
                        body, {"detail": "Project context content cannot be empty"}
                    )

                    status, body = await asgi_request(
                        "PUT",
                        "/projects/missing_project/context",
                        {"content": "valid context"},
                    )
                    self.assertEqual(status, 404)
                    self.assertEqual(
                        body, {"detail": "Project not found in Core Index"}
                    )

                    status, body = await asgi_request(
                        "POST", "/projects?name="
                    )
                    self.assertEqual(status, 400)
                    self.assertEqual(
                        body, {"detail": "Project name cannot be empty"}
                    )

                    # Task creation and status update validation and not-found cases.
                    status, body = await asgi_request(
                        "POST",
                        "/projects/missing_project/tasks",
                        {"name": "Valid task"},
                    )
                    self.assertEqual(status, 404)
                    self.assertEqual(body, {"detail": "Project not found"})

                    status, body = await asgi_request(
                        "POST",
                        f"/projects/{project_id}/tasks",
                        {"name": "   "},
                    )
                    self.assertEqual(status, 400)
                    self.assertEqual(
                        body, {"detail": "Invalid request parameters"}
                    )

                    status, body = await asgi_request(
                        "PUT",
                        "/tasks/missing_task/status",
                        {"status": "completed"},
                    )
                    self.assertEqual(status, 404)
                    self.assertEqual(body, {"detail": "Task not found"})

                    status, body = await asgi_request(
                        "PUT",
                        "/tasks/missing_task/status",
                        {"status": "invalid"},
                    )
                    self.assertEqual(status, 400)
                    self.assertEqual(
                        body, {"detail": "Invalid request parameters"}
                    )

                    # Daily-log and handoff validation/not-found responses.
                    status, body = await asgi_request(
                        "POST", "/logs", {"entry": ""}
                    )
                    self.assertEqual(status, 400)
                    self.assertEqual(body, {"detail": "Log entry cannot be empty"})

                    status, body = await asgi_request(
                        "POST",
                        "/logs",
                        {"entry": "valid entry", "project_id": "missing_project"},
                    )
                    self.assertEqual(status, 404)
                    self.assertEqual(body, {"detail": "Project not found"})

                    status, body = await asgi_request(
                        "POST",
                        "/handoffs",
                        {"title": "  ", "content": "body"},
                    )
                    self.assertEqual(status, 400)
                    self.assertEqual(
                        body, {"detail": "Handoff title cannot be empty"}
                    )

                    status, body = await asgi_request(
                        "DELETE",
                        "/resources",
                        {"resource_type": "task", "resource_id": "missing_task"},
                    )
                    self.assertEqual(status, 404)
                    self.assertEqual(body, {"detail": "Resource not found"})

                    status, body = await asgi_request(
                        "DELETE",
                        "/resources",
                        {"resource_type": "unknown", "resource_id": "any_id"},
                    )
                    self.assertEqual(status, 400)
                    self.assertEqual(body, {"detail": "Invalid request parameters"})

                    status, body = await asgi_request(
                        "DELETE",
                        "/resources",
                        {"resource_type": "file", "resource_id": "file_id"},
                    )
                    self.assertEqual(status, 400)
                    self.assertEqual(body, {"detail": "Invalid request parameters"})

                    # Generic document reading: missing IDs and forbidden paths.
                    status, body = await asgi_request("GET", "/read/missing_document")
                    self.assertEqual(status, 404)
                    self.assertEqual(
                        body, {"detail": "Document not found in Core Index"}
                    )
                    database.add_entry(
                        "missing_markdown_document",
                        "document",
                        "Missing Markdown",
                        "storage/markdown/missing.md",
                    )
                    status, body = await asgi_request(
                        "GET", "/read/missing_markdown_document"
                    )
                    self.assertEqual(status, 404)
                    self.assertEqual(
                        body,
                        {
                            "detail": "Document exists in Index but could not be found in storage"
                        },
                    )
                    database.add_entry(
                        "forbidden_document",
                        "document",
                        "Forbidden document",
                        str(outside_file),
                    )
                    status, body = await asgi_request(
                        "GET", "/read/forbidden_document"
                    )
                    self.assertEqual(status, 403)
                    self.assertEqual(
                        body,
                        {"detail": "Access to this document path is forbidden"},
                    )

                    # Exact-name ambiguity and recovery-required responses at the route boundary.
                    for document_id in ("duplicate_one", "duplicate_two"):
                        database.add_entry(
                            document_id,
                            "document",
                            "Duplicate route name",
                            f"storage/markdown/{document_id}.md",
                        )
                    status, body = await asgi_request(
                        "GET",
                        f"/find/{quote('Duplicate route name', safe='')}",
                    )
                    self.assertEqual(status, 409)
                    self.assertEqual(
                        body, {"detail": "Multiple documents match this name"}
                    )
                    status, body = await asgi_request(
                        "GET", f"/find/{quote('Missing route name', safe='')}"
                    )
                    self.assertEqual(status, 404)
                    self.assertEqual(
                        body, {"detail": "Document not found in Core Index"}
                    )

                    with patch.object(
                        main,
                        "update_indexed_document_with_markdown",
                        side_effect=main.RecoveryRequiredError(
                            "simulated uncertain rollback"
                        ),
                    ):
                        status, body = await asgi_request(
                            "PUT",
                            f"/projects/{project_id}/context",
                            {"content": "replacement context"},
                        )
                    self.assertEqual(status, 500)
                    self.assertEqual(
                        body,
                        {
                            "detail": "Recovery required: simulated uncertain rollback"
                        },
                    )


if __name__ == "__main__":
    unittest.main()
