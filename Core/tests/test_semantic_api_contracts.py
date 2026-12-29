import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

import index.database as database
import main


async def asgi_request(method, url, body=None):
    parsed = urlsplit(url)
    payload = b"" if body is None else json.dumps(body).encode("utf-8")
    events = [{"type": "http.request", "body": payload, "more_body": False}]
    sent = []

    async def receive():
        return events.pop(0) if events else {"type": "http.disconnect"}

    async def send(event):
        sent.append(event)

    await main.app(
        {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": method.upper(),
            "scheme": "http",
            "path": parsed.path,
            "raw_path": parsed.path.encode("ascii"),
            "query_string": parsed.query.encode("ascii"),
            "root_path": "",
            "headers": [(b"host", b"testserver"), (b"content-type", b"application/json")],
            "server": ("testserver", 80),
            "client": ("testclient", 12345),
        }, receive, send
    )
    start = next(item for item in sent if item["type"] == "http.response.start")
    content = b"".join(item.get("body", b"") for item in sent if item["type"] == "http.response.body")
    return start["status"], json.loads(content) if content else None


class SemanticApiContractTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.db_patch = patch.object(database, "DATABASE_PATH", self.root / "index" / "core.db")
        self.storage_patch = patch.object(main, "CORE_STORAGE_ROOT", self.root / "CoreStorage")
        self.db_patch.start()
        self.storage_patch.start()
        self.lifespan = main.app.router.lifespan_context(main.app)
        await self.lifespan.__aenter__()

    async def asyncTearDown(self):
        await self.lifespan.__aexit__(None, None, None)
        self.storage_patch.stop()
        self.db_patch.stop()
        self.temp.cleanup()

    async def test_final_resource_routes_and_search_response_shapes(self):
        status, folder = await asgi_request("POST", "/resources", {"resource_type": "folder", "name": "contract"})
        self.assertEqual(status, 200)
        self.assertEqual(set(folder), {"id", "type", "name", "location"})
        status, doc = await asgi_request("POST", "/resources", {"resource_type": "document", "name": "spec.md", "parent_id": folder["id"], "content": "api contract marker"})
        self.assertEqual(status, 200)
        status, read = await asgi_request("GET", f"/resources/{doc['id']}")
        self.assertEqual(status, 200)
        self.assertEqual(read["content"], "api contract marker")
        status, edit = await asgi_request("PUT", f"/resources/{doc['id']}", {"mode": "append", "content": "appended"})
        self.assertEqual(status, 200)
        self.assertEqual(edit["content"], "api contract marker\nappended")
        status, renamed = await asgi_request("PATCH", f"/resources/{doc['id']}/name", {"name": "renamed.md"})
        self.assertEqual(status, 200)
        status, moved = await asgi_request("PATCH", f"/resources/{doc['id']}/location", {"parent_id": None})
        self.assertEqual(status, 200)
        self.assertEqual(moved["id"], doc["id"])
        status, search = await asgi_request("GET", "/search/contract")
        self.assertEqual(status, 200)
        self.assertEqual(set(search), {"query", "results"})
        self.assertEqual(set(search["results"][0]), {"id", "type", "name", "location", "parent_id", "metadata"})
        status, deleted = await asgi_request("DELETE", f"/resources/{doc['id']}")
        self.assertEqual(status, 200)
        self.assertEqual(deleted, {"resource_type": "document", "resource_id": doc["id"]})

    async def test_read_response_shapes_are_recursive_and_documented(self):
        status, root = await asgi_request(
            "POST", "/resources", {"resource_type": "folder", "name": "read-root"}
        )
        self.assertEqual(status, 200)
        status, nested = await asgi_request(
            "POST",
            "/resources",
            {
                "resource_type": "folder",
                "name": "nested",
                "parent_id": root["id"],
            },
        )
        self.assertEqual(status, 200)
        status, document = await asgi_request(
            "POST",
            "/resources",
            {
                "resource_type": "document",
                "name": "leaf.md",
                "parent_id": nested["id"],
                "content": "nested read content",
            },
        )
        self.assertEqual(status, 200)

        status, read_document = await asgi_request(
            "GET", f"/resources/{document['id']}"
        )
        self.assertEqual(status, 200)
        self.assertEqual(
            read_document,
            {
                "id": document["id"],
                "type": "document",
                "name": "leaf.md",
                "location": document["location"],
                "content": "nested read content",
            },
        )

        status, read_folder = await asgi_request("GET", f"/resources/{root['id']}")
        self.assertEqual(status, 200)
        self.assertEqual(
            read_folder,
            {
                "id": root["id"],
                "type": "folder",
                "name": "read-root",
                "location": root["location"],
                "children": [
                    {
                        "id": nested["id"],
                        "type": "folder",
                        "name": "nested",
                        "location": nested["location"],
                        "children": [
                            {
                                "id": document["id"],
                                "type": "document",
                                "name": "leaf.md",
                                "location": document["location"],
                            }
                        ],
                    }
                ],
            },
        )

        openapi = main.app.openapi()
        read_operation = openapi["paths"]["/resources/{resource_id}"]["get"]
        read_schema = read_operation["responses"]["200"]["content"][
            "application/json"
        ]["schema"]
        self.assertEqual(
            {item["$ref"] for item in read_schema["anyOf"]},
            {
                "#/components/schemas/MarkdownReadResponse",
                "#/components/schemas/FolderReadResponse",
            },
        )
        tree_children_schema = openapi["components"]["schemas"][
            "FolderTreeItemResponse"
        ]["properties"]["children"]
        self.assertIn(
            "#/components/schemas/FolderTreeItemResponse",
            str(tree_children_schema),
        )
        self.assertIn("403", read_operation["responses"])
        self.assertIn("404", read_operation["responses"])

    async def test_delete_folder_response_and_error_contracts(self):
        status, folder = await asgi_request(
            "POST", "/resources", {"resource_type": "folder", "name": "delete-response"}
        )
        self.assertEqual(status, 200)
        status, nested = await asgi_request(
            "POST",
            "/resources",
            {
                "resource_type": "folder",
                "name": "nested",
                "parent_id": folder["id"],
            },
        )
        self.assertEqual(status, 200)
        status, _ = await asgi_request(
            "POST",
            "/resources",
            {
                "resource_type": "document",
                "name": "child.md",
                "parent_id": nested["id"],
                "content": "child content",
            },
        )
        self.assertEqual(status, 200)

        status, deleted = await asgi_request("DELETE", f"/resources/{folder['id']}")
        self.assertEqual(status, 200)
        self.assertEqual(
            deleted,
            {"resource_type": "folder", "resource_id": folder["id"]},
        )

        status, body = await asgi_request("DELETE", "/resources/missing-resource")
        self.assertEqual(status, 404)
        self.assertEqual(body, {"detail": "Resource not found"})

        root_sentinel = self.root / "CoreStorage" / "keep.txt"
        root_sentinel.write_text("keep storage root", encoding="utf-8")
        database.add_entry(
            "indexed_storage_root",
            "folder",
            "CoreStorage",
            str(self.root / "CoreStorage"),
        )
        database.index_document(
            "indexed_storage_root", "CoreStorage", "root protection marker"
        )
        status, body = await asgi_request(
            "DELETE", "/resources/indexed_storage_root"
        )
        self.assertEqual(status, 409)
        self.assertEqual(body, {"detail": "CoreStorage root cannot be deleted"})
        self.assertEqual(root_sentinel.read_text(encoding="utf-8"), "keep storage root")

        openapi = main.app.openapi()
        delete_operation = openapi["paths"]["/resources/{resource_id}"]["delete"]
        success_schema = delete_operation["responses"]["200"]["content"][
            "application/json"
        ]["schema"]
        self.assertEqual(
            success_schema["$ref"], "#/components/schemas/DeleteResourceResponse"
        )
        for status_code in ("400", "403", "404", "409", "500"):
            self.assertIn(status_code, delete_operation["responses"])

    async def test_project_read_compatibility_and_unchanged_task_commands(self):
        project = main.create_project("Compatibility Project")
        status, read_project = await asgi_request("GET", f"/resources/{project['id']}")
        self.assertEqual(status, 200)
        self.assertEqual(read_project["type"], "project")
        self.assertIn("Compatibility Project", read_project["content"])
        status, edited_project = await asgi_request(
            "PUT",
            f"/resources/{project['id']}",
            {"content": "updated project context", "mode": "replace"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(edited_project["type"], "project")
        self.assertEqual(edited_project["content"], "updated project context")

        status, task = await asgi_request("POST", f"/projects/{project['id']}/tasks", {"name": "unchanged task"})
        self.assertEqual(status, 200)
        self.assertEqual(task["status"], "pending")
        status, updated = await asgi_request("PUT", f"/tasks/{task['id']}/status", {"status": "completed"})
        self.assertEqual(status, 200)
        self.assertEqual(updated["status"], "completed")

    async def test_obsolete_resource_command_routes_are_not_exposed(self):
        for method, path in (
            ("POST", "/projects?name=old"),
            ("GET", "/read/old"),
            ("GET", "/find/old"),
            ("POST", "/logs"),
            ("POST", "/handoffs"),
            ("DELETE", "/resources"),
        ):
            with self.subTest(method=method, path=path):
                status, _ = await asgi_request(method, path, {})
                self.assertEqual(status, 404)

        paths = main.app.openapi()["paths"]
        self.assertNotIn("/projects", paths)
        self.assertNotIn("/read/{document_id}", paths)
        self.assertNotIn("/find/{name}", paths)
        self.assertNotIn("/logs", paths)
        self.assertNotIn("/handoffs", paths)
        self.assertNotIn("delete", paths["/resources"])

    async def test_openapi_matches_nine_command_responses_and_validation_status(self):
        paths = main.app.openapi()["paths"]
        response_references = {
            ("/resources", "post"): "#/components/schemas/ResourceResponse",
            ("/resources/{resource_id}", "put"): "#/components/schemas/MarkdownReadResponse",
            ("/resources/{resource_id}/name", "patch"): "#/components/schemas/ResourceResponse",
            ("/resources/{resource_id}/location", "patch"): "#/components/schemas/ResourceResponse",
            ("/resources/{resource_id}", "delete"): "#/components/schemas/DeleteResourceResponse",
            ("/search/{query}", "get"): "#/components/schemas/SearchCoreResponse",
            ("/projects/{project_id}/tasks", "post"): "#/components/schemas/TaskResponse",
            ("/tasks/{task_id}/status", "put"): "#/components/schemas/TaskResponse",
        }
        for (path, method), expected_schema in response_references.items():
            with self.subTest(path=path, method=method):
                operation = paths[path][method]
                self.assertEqual(operation["responses"]["200"]["content"][
                    "application/json"
                ]["schema"]["$ref"], expected_schema)
                self.assertNotIn("422", operation["responses"])

        read_schema = paths["/resources/{resource_id}"]["get"]["responses"]["200"][
            "content"
        ]["application/json"]["schema"]
        self.assertEqual(
            {item["$ref"] for item in read_schema["anyOf"]},
            {
                "#/components/schemas/MarkdownReadResponse",
                "#/components/schemas/FolderReadResponse",
            },
        )
        task_list_operation = paths["/projects/{project_id}/tasks"]["get"]
        task_list_schema = task_list_operation["responses"]["200"]["content"][
            "application/json"
        ]["schema"]
        self.assertEqual(task_list_schema["type"], "array")
        self.assertEqual(
            task_list_schema["items"]["$ref"], "#/components/schemas/TaskResponse"
        )
        self.assertNotIn("422", task_list_operation["responses"])
        body_operations = (
            ("/resources", "post"),
            ("/resources/{resource_id}", "put"),
            ("/resources/{resource_id}/name", "patch"),
            ("/resources/{resource_id}/location", "patch"),
            ("/projects/{project_id}/tasks", "post"),
            ("/tasks/{task_id}/status", "put"),
        )
        for path, method in body_operations:
            with self.subTest(validation_path=path, validation_method=method):
                responses = paths[path][method]["responses"]
                self.assertIn("400", responses)
                self.assertNotIn("422", responses)
                self.assertEqual(
                    responses["400"]["content"]["application/json"]["schema"]["$ref"],
                    "#/components/schemas/ErrorResponse",
                )

    async def test_resource_request_validation_and_not_found_contract(self):
        status, body = await asgi_request("POST", "/resources", {"resource_type": "pdf", "name": "x.pdf"})
        self.assertEqual(status, 400)
        self.assertEqual(body, {"detail": "Invalid request parameters"})
        status, body = await asgi_request("POST", "/resources", {"resource_type": "document", "name": "x.txt"})
        self.assertEqual(status, 400)
        self.assertEqual(body, {"detail": "Markdown file names must end in .md"})
        status, body = await asgi_request("GET", "/resources/missing")
        self.assertEqual(status, 404)
        self.assertEqual(body, {"detail": "Resource not found"})


if __name__ == "__main__":
    unittest.main()
