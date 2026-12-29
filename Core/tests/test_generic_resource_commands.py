import json
import sqlite3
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
        },
        receive,
        send,
    )
    start = next(item for item in sent if item["type"] == "http.response.start")
    content = b"".join(item.get("body", b"") for item in sent if item["type"] == "http.response.body")
    return start["status"], json.loads(content) if content else None


class GenericResourceCommandTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.storage = self.root / "CoreStorage"
        self.db_patch = patch.object(database, "DATABASE_PATH", self.root / "index" / "core.db")
        self.storage_patch = patch.object(main, "CORE_STORAGE_ROOT", self.storage)
        self.db_patch.start()
        self.storage_patch.start()
        self.lifespan = main.app.router.lifespan_context(main.app)
        await self.lifespan.__aenter__()

    async def asyncTearDown(self):
        await self.lifespan.__aexit__(None, None, None)
        self.storage_patch.stop()
        self.db_patch.stop()
        self.temp.cleanup()

    async def restart_application(self):
        await self.lifespan.__aexit__(None, None, None)
        self.lifespan = main.app.router.lifespan_context(main.app)
        await self.lifespan.__aenter__()

    async def test_create_recursive_read_replace_append_and_search(self):
        status, folder = await asgi_request("POST", "/resources", {"resource_type": "folder", "name": "notes"})
        self.assertEqual(status, 200)
        status, nested = await asgi_request("POST", "/resources", {"resource_type": "folder", "name": "nested", "parent_id": folder["id"]})
        self.assertEqual(status, 200)
        status, document = await asgi_request("POST", "/resources", {"resource_type": "document", "name": "first.md", "parent_id": nested["id"], "content": "original"})
        self.assertEqual(status, 200)
        document_path = self.storage / document["location"]
        self.assertEqual(document_path.read_text(encoding="utf-8"), "original")
        self.assertEqual(database.get_entry(document["id"])[3], document["location"])
        self.assertIn(document["id"], [row[0] for row in database.search_index("original")])
        status, read = await asgi_request("GET", f"/resources/{folder['id']}")
        self.assertEqual(status, 200)
        self.assertEqual(read["children"][0]["id"], nested["id"])
        self.assertEqual(read["children"][0]["children"][0]["id"], document["id"])
        self.assertNotIn("content", read["children"][0]["children"][0])

        status, replaced = await asgi_request("PUT", f"/resources/{document['id']}", {"content": "replacement marker", "mode": "replace"})
        self.assertEqual(status, 200)
        self.assertEqual(replaced["content"], "replacement marker")
        self.assertEqual(database.search_index("original"), [])
        self.assertIn(document["id"], [row[0] for row in database.search_index("replacement")])
        status, appended = await asgi_request("PUT", f"/resources/{document['id']}", {"content": "appended marker", "mode": "append"})
        self.assertEqual(status, 200)
        self.assertEqual(appended["content"], "replacement marker\nappended marker")
        status, result = await asgi_request("GET", "/search/appended")
        self.assertEqual(status, 200)
        self.assertIn(document["id"], [item["id"] for item in result["results"]])

    async def test_nested_resource_tree_rename_move_and_search_persist_after_restart(self):
        status, destination = await asgi_request(
            "POST", "/resources", {"resource_type": "folder", "name": "persist-destination"}
        )
        self.assertEqual(status, 200)
        status, source = await asgi_request(
            "POST", "/resources", {"resource_type": "folder", "name": "persist-source"}
        )
        self.assertEqual(status, 200)
        status, nested = await asgi_request(
            "POST",
            "/resources",
            {
                "resource_type": "folder",
                "name": "nested",
                "parent_id": source["id"],
            },
        )
        self.assertEqual(status, 200)
        status, deeper = await asgi_request(
            "POST",
            "/resources",
            {
                "resource_type": "folder",
                "name": "deeper",
                "parent_id": nested["id"],
            },
        )
        self.assertEqual(status, 200)
        status, document = await asgi_request(
            "POST",
            "/resources",
            {
                "resource_type": "document",
                "name": "persistent.md",
                "parent_id": nested["id"],
                "content": "renamephasecontent",
            },
        )
        self.assertEqual(status, 200)
        status, deep_document = await asgi_request(
            "POST",
            "/resources",
            {
                "resource_type": "document",
                "name": "deep.md",
                "parent_id": deeper["id"],
                "content": "deepmovepersistcontent",
            },
        )
        self.assertEqual(status, 200)
        status, unrelated = await asgi_request(
            "POST",
            "/resources",
            {
                "resource_type": "document",
                "name": "unrelated.md",
                "content": "outside-folder-content",
            },
        )
        self.assertEqual(status, 200)

        async def assert_search_location(query, resource_id, location):
            search_status, search_result = await asgi_request("GET", f"/search/{query}")
            self.assertEqual(search_status, 200)
            matching = [item for item in search_result["results"] if item["id"] == resource_id]
            self.assertEqual(len(matching), 1)
            self.assertEqual(matching[0]["location"], location)

        status, renamed = await asgi_request(
            "PATCH", f"/resources/{source['id']}/name", {"name": "renamed-source"}
        )
        self.assertEqual(status, 200)
        self.assertEqual(renamed["id"], source["id"])

        renamed_source_location = "storage/folders/renamed-source"
        renamed_nested_location = f"{renamed_source_location}/nested"
        renamed_deeper_location = f"{renamed_nested_location}/deeper"
        renamed_document_location = f"{renamed_nested_location}/persistent.md"
        renamed_deep_document_location = f"{renamed_deeper_location}/deep.md"
        for resource_id, name, location, parent_id in (
            (source["id"], "renamed-source", renamed_source_location, None),
            (nested["id"], "nested", renamed_nested_location, source["id"]),
            (deeper["id"], "deeper", renamed_deeper_location, nested["id"]),
            (document["id"], "persistent.md", renamed_document_location, nested["id"]),
            (deep_document["id"], "deep.md", renamed_deep_document_location, deeper["id"]),
        ):
            row = database.get_entry(resource_id)
            self.assertEqual(row[2:5], (name, location, parent_id))
            self.assertTrue((self.storage / location).exists())

        self.assertFalse((self.storage / "storage" / "folders" / "persist-source").exists())
        for query, resource_id, location in (
            ("nested", nested["id"], renamed_nested_location),
            ("deeper", deeper["id"], renamed_deeper_location),
            ("renamephasecontent", document["id"], renamed_document_location),
            ("deepmovepersistcontent", deep_document["id"], renamed_deep_document_location),
        ):
            await assert_search_location(query, resource_id, location)

        status, rename_read = await asgi_request(
            "GET", f"/resources/{deep_document['id']}"
        )
        self.assertEqual(status, 200)
        self.assertEqual(rename_read["content"], "deepmovepersistcontent")

        status, moved = await asgi_request(
            "PATCH",
            f"/resources/{source['id']}/location",
            {"parent_id": destination["id"]},
        )
        self.assertEqual(status, 200)
        self.assertEqual(moved["id"], source["id"])

        moved_source_location = "storage/folders/persist-destination/renamed-source"
        moved_nested_location = f"{moved_source_location}/nested"
        moved_deeper_location = f"{moved_nested_location}/deeper"
        moved_document_location = f"{moved_nested_location}/persistent.md"
        moved_deep_document_location = f"{moved_deeper_location}/deep.md"
        for query, resource_id, location in (
            ("nested", nested["id"], moved_nested_location),
            ("deeper", deeper["id"], moved_deeper_location),
            ("renamephasecontent", document["id"], moved_document_location),
            ("deepmovepersistcontent", deep_document["id"], moved_deep_document_location),
        ):
            await assert_search_location(query, resource_id, location)

        await self.restart_application()

        expected_source_location = moved_source_location
        expected_nested_location = f"{expected_source_location}/nested"
        expected_deeper_location = f"{expected_nested_location}/deeper"
        expected_document_location = f"{expected_nested_location}/persistent.md"
        expected_deep_document_location = f"{expected_deeper_location}/deep.md"
        source_entry = database.get_entry(source["id"])
        nested_entry = database.get_entry(nested["id"])
        deeper_entry = database.get_entry(deeper["id"])
        document_entry = database.get_entry(document["id"])
        deep_document_entry = database.get_entry(deep_document["id"])
        self.assertEqual(source_entry[2:5], ("renamed-source", expected_source_location, destination["id"]))
        self.assertEqual(nested_entry[2:5], ("nested", expected_nested_location, source["id"]))
        self.assertEqual(deeper_entry[2:5], ("deeper", expected_deeper_location, nested["id"]))
        self.assertEqual(document_entry[2:5], ("persistent.md", expected_document_location, nested["id"]))
        self.assertEqual(deep_document_entry[2:5], ("deep.md", expected_deep_document_location, deeper["id"]))

        source_path = self.storage / expected_source_location
        nested_path = self.storage / expected_nested_location
        deeper_path = self.storage / expected_deeper_location
        document_path = self.storage / expected_document_location
        deep_document_path = self.storage / expected_deep_document_location
        self.assertTrue(source_path.is_dir())
        self.assertTrue(nested_path.is_dir())
        self.assertTrue(deeper_path.is_dir())
        self.assertTrue(document_path.is_file())
        self.assertTrue(deep_document_path.is_file())
        self.assertEqual(document_path.read_text(encoding="utf-8"), "renamephasecontent")
        self.assertEqual(deep_document_path.read_text(encoding="utf-8"), "deepmovepersistcontent")
        self.assertFalse((self.storage / "storage" / "folders" / "persist-source").exists())
        self.assertEqual(
            database.get_entry(unrelated["id"])[2:5],
            ("unrelated.md", unrelated["location"], None),
        )
        self.assertEqual(
            (self.storage / unrelated["location"]).read_text(encoding="utf-8"),
            "outside-folder-content",
        )

        status, tree = await asgi_request("GET", f"/resources/{source['id']}")
        self.assertEqual(status, 200)
        self.assertEqual(tree["id"], source["id"])
        self.assertEqual(tree["name"], "renamed-source")
        self.assertEqual(tree["location"], expected_source_location)
        tree_by_id = {}

        def collect_tree(node):
            tree_by_id[node["id"]] = node
            for child in node.get("children", []):
                collect_tree(child)

        collect_tree(tree)
        self.assertEqual(tree_by_id[nested["id"]]["location"], expected_nested_location)
        self.assertEqual(tree_by_id[deeper["id"]]["location"], expected_deeper_location)
        self.assertEqual(tree_by_id[document["id"]]["location"], expected_document_location)
        self.assertEqual(
            tree_by_id[deep_document["id"]]["location"],
            expected_deep_document_location,
        )
        status, read_document = await asgi_request(
            "GET", f"/resources/{document['id']}"
        )
        self.assertEqual(status, 200)
        self.assertEqual(read_document["content"], "renamephasecontent")
        status, read_deep_document = await asgi_request(
            "GET", f"/resources/{deep_document['id']}"
        )
        self.assertEqual(status, 200)
        self.assertEqual(read_deep_document["content"], "deepmovepersistcontent")

        status, search = await asgi_request("GET", "/search/deepmovepersistcontent")
        self.assertEqual(status, 200)
        self.assertEqual(len(search["results"]), 1)
        self.assertEqual(search["results"][0]["id"], deep_document["id"])
        self.assertEqual(search["results"][0]["location"], expected_deep_document_location)

        status, outside_search = await asgi_request("GET", "/search/outside-folder-content")
        self.assertEqual(status, 200)
        self.assertEqual([item["id"] for item in outside_search["results"]], [unrelated["id"]])

    async def test_task_project_relationship_and_status_persist_after_restart(self):
        project = main.create_project("Restart Persistence Project")
        status, task = await asgi_request(
            "POST",
            f"/projects/{project['id']}/tasks",
            {"name": "Persist task", "description": "Verify task persistence"},
        )
        self.assertEqual(status, 200)
        status, updated = await asgi_request(
            "PUT", f"/tasks/{task['id']}/status", {"status": "blocked"}
        )
        self.assertEqual(status, 200)
        self.assertEqual(updated["status"], "blocked")

        await self.restart_application()

        status, tasks = await asgi_request("GET", f"/projects/{project['id']}/tasks")
        self.assertEqual(status, 200)
        self.assertEqual(len(tasks), 1)
        self.assertEqual(
            tasks[0],
            {
                "id": task["id"],
                "project_id": project["id"],
                "name": "Persist task",
                "description": "Verify task persistence",
                "status": "blocked",
                "created_at": task["created_at"],
                "updated_at": updated["updated_at"],
                "parent_task_id": None,
                "level": 0,
            },
        )
        self.assertIsNotNone(database.get_project(project["id"]))
        self.assertEqual(database.get_entry(project["id"])[1], "project")

    async def test_rename_move_and_recursive_delete_preserve_unrelated_resources(self):
        _, source = await asgi_request("POST", "/resources", {"resource_type": "folder", "name": "source"})
        _, source_child = await asgi_request("POST", "/resources", {"resource_type": "folder", "name": "inside", "parent_id": source["id"]})
        _, destination = await asgi_request("POST", "/resources", {"resource_type": "folder", "name": "destination"})
        _, doc = await asgi_request("POST", "/resources", {"resource_type": "document", "name": "before.md", "parent_id": source["id"], "content": "owned content"})
        _, rename_conflict = await asgi_request("POST", "/resources", {"resource_type": "document", "name": "taken.md", "parent_id": source["id"], "content": "keep"})
        _, move_conflict = await asgi_request("POST", "/resources", {"resource_type": "document", "name": "after.md", "parent_id": destination["id"], "content": "keep destination"})
        _, unrelated = await asgi_request("POST", "/resources", {"resource_type": "document", "name": "unrelated.md", "content": "preserve this"})

        status, _ = await asgi_request("PATCH", f"/resources/{doc['id']}/name", {"name": "taken.md"})
        self.assertEqual(status, 409)
        status, renamed = await asgi_request("PATCH", f"/resources/{doc['id']}/name", {"name": "after.md"})
        self.assertEqual(status, 200)
        self.assertEqual(renamed["id"], doc["id"])
        status, _ = await asgi_request("PATCH", f"/resources/{doc['id']}/location", {"parent_id": destination["id"]})
        self.assertEqual(status, 409)
        status, _ = await asgi_request("DELETE", f"/resources/{move_conflict['id']}")
        self.assertEqual(status, 200)
        status, moved = await asgi_request("PATCH", f"/resources/{doc['id']}/location", {"parent_id": destination["id"]})
        self.assertEqual(status, 200)
        self.assertEqual(moved["location"], "storage/folders/destination/after.md")
        moved_entry = database.get_entry(doc["id"])
        self.assertEqual(moved_entry[3], moved["location"])
        self.assertEqual(moved_entry[4], destination["id"])
        self.assertEqual(database.search_index("before"), [])
        self.assertIn(doc["id"], [row[0] for row in database.search_index("after")])
        self.assertEqual(main.read_document(doc["id"])["content"], "owned content")

        status, conflict = await asgi_request("PATCH", f"/resources/{source['id']}/location", {"parent_id": source_child["id"]})
        self.assertEqual(status, 409)
        self.assertEqual(main.read_document(unrelated["id"])["content"], "preserve this")

        status, deleted = await asgi_request("DELETE", f"/resources/{source['id']}")
        self.assertEqual(status, 200)
        self.assertIsNone(database.get_entry(source["id"]))
        self.assertIsNone(database.get_entry(source_child["id"]))
        self.assertIsNone(database.get_entry(rename_conflict["id"]))
        self.assertNotIn(rename_conflict["id"], [row[0] for row in database.search_index("keep")])
        self.assertIsNotNone(database.get_entry(doc["id"]))
        self.assertIn(doc["id"], [row[0] for row in database.search_index("owned")])
        self.assertTrue((self.storage / "storage" / "folders" / "destination" / "after.md").is_file())
        self.assertEqual(main.read_document(doc["id"])["content"], "owned content")
        self.assertEqual(main.read_document(unrelated["id"])["content"], "preserve this")
        self.assertEqual(database.search_index("preserve")[0][0], unrelated["id"])

    async def test_storage_root_cannot_be_deleted_by_generic_resource_command(self):
        sentinel = self.storage / "root-sentinel.txt"
        sentinel.write_text("retain root", encoding="utf-8")
        database.add_entry(
            "indexed_storage_root",
            "folder",
            "CoreStorage",
            str(self.storage),
        )
        database.index_document(
            "indexed_storage_root", "CoreStorage", "root protection marker"
        )

        status, body = await asgi_request(
            "DELETE", "/resources/indexed_storage_root"
        )

        self.assertEqual(status, 409)
        self.assertEqual(body, {"detail": "CoreStorage root cannot be deleted"})
        self.assertTrue(self.storage.is_dir())
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "retain root")
        self.assertIsNotNone(database.get_entry("indexed_storage_root"))
        self.assertIn(
            "indexed_storage_root",
            [row[0] for row in database.search_index("protection")],
        )

    async def test_failed_create_removes_markdown_and_leaves_no_index_record(self):
        request = main.CreateResourceRequest(
            resource_type="document",
            name="failed-create.md",
            content="failedcreatemarker",
        )
        path = self.storage / "storage" / "markdown" / request.name

        with patch.object(
            main,
            "create_resource_record",
            side_effect=sqlite3.OperationalError("simulated database failure"),
        ):
            with self.assertRaisesRegex(sqlite3.OperationalError, "simulated database failure"):
                main.create_resource(request)

        self.assertFalse(path.exists())
        self.assertEqual(database.search_index("failedcreatemarker"), [])

    async def test_failed_edit_restores_markdown_and_search_index(self):
        status, document = await asgi_request(
            "POST",
            "/resources",
            {
                "resource_type": "document",
                "name": "edit-rollback.md",
                "content": "editoldmarker",
            },
        )
        self.assertEqual(status, 200)
        path = self.storage / document["location"]

        with patch.object(
            database,
            "_replace_indexed_content",
            side_effect=sqlite3.OperationalError("simulated index failure"),
        ):
            with self.assertRaisesRegex(sqlite3.OperationalError, "simulated index failure"):
                main.edit_resource(
                    document["id"],
                    main.EditResourceRequest(content="editnewmarker", mode="replace"),
                )

        self.assertEqual(path.read_text(encoding="utf-8"), "editoldmarker")
        self.assertIn(document["id"], [row[0] for row in database.search_index("editoldmarker")])
        self.assertEqual(database.search_index("editnewmarker"), [])
        await self.restart_application()
        self.assertEqual(main.read_document(document["id"])["content"], "editoldmarker")

    async def test_failed_move_restores_old_path_and_database_metadata(self):
        _, source = await asgi_request(
            "POST", "/resources", {"resource_type": "folder", "name": "move-source"}
        )
        _, destination = await asgi_request(
            "POST", "/resources", {"resource_type": "folder", "name": "move-destination"}
        )
        _, document = await asgi_request(
            "POST",
            "/resources",
            {
                "resource_type": "document",
                "name": "move-before.md",
                "parent_id": source["id"],
                "content": "movefailuremarker",
            },
        )
        old_path = self.storage / document["location"]
        original_get_connection = database.get_connection

        class CommitFailingConnection:
            def __init__(self, connection):
                self.connection = connection

            def __getattr__(self, name):
                return getattr(self.connection, name)

            def commit(self):
                raise sqlite3.OperationalError("simulated move commit failure")

        with patch.object(
            database,
            "get_connection",
            side_effect=lambda: CommitFailingConnection(original_get_connection()),
        ):
            with self.assertRaises(main.HTTPException) as raised:
                main._relocate_resource(document["id"], "move-after.md", destination["id"])

        self.assertEqual(raised.exception.status_code, 500)
        self.assertTrue(old_path.is_file())
        self.assertFalse(
            (self.storage / "storage" / "folders" / "move-destination" / "move-after.md").exists()
        )
        entry = database.get_entry(document["id"])
        self.assertEqual(entry[2], "move-before.md")
        self.assertEqual(entry[3], document["location"])
        self.assertEqual(entry[4], source["id"])
        self.assertIn(document["id"], [row[0] for row in database.search_index("movefailuremarker")])
        await self.restart_application()
        self.assertEqual(main.read_document(document["id"])["content"], "movefailuremarker")

    async def test_failed_recursive_delete_restores_tree_database_and_search_index(self):
        _, folder = await asgi_request(
            "POST", "/resources", {"resource_type": "folder", "name": "delete-rollback"}
        )
        _, nested = await asgi_request(
            "POST",
            "/resources",
            {
                "resource_type": "folder",
                "name": "nested",
                "parent_id": folder["id"],
            },
        )
        _, document = await asgi_request(
            "POST",
            "/resources",
            {
                "resource_type": "document",
                "name": "rollback-child.md",
                "parent_id": nested["id"],
                "content": "deleterollbackmarker",
            },
        )
        folder_path = self.storage / folder["location"]
        original_get_connection = database.get_connection

        class CommitFailingConnection:
            def __init__(self, connection):
                self.connection = connection

            def __getattr__(self, name):
                return getattr(self.connection, name)

            def commit(self):
                raise sqlite3.OperationalError("simulated recursive delete commit failure")

        with patch.object(
            database,
            "get_connection",
            side_effect=lambda: CommitFailingConnection(original_get_connection()),
        ):
            with self.assertRaisesRegex(
                sqlite3.OperationalError, "simulated recursive delete commit failure"
            ):
                main.delete_resource("folder", folder["id"])

        self.assertTrue(folder_path.is_dir())
        self.assertTrue((self.storage / document["location"]).is_file())
        for resource_id in (folder["id"], nested["id"], document["id"]):
            self.assertIsNotNone(database.get_entry(resource_id))
        self.assertIn(
            document["id"],
            [row[0] for row in database.search_index("deleterollbackmarker")],
        )
        await self.restart_application()
        self.assertEqual(main.read_document(document["id"])["content"], "deleterollbackmarker")

    async def test_validation_not_found_and_obsolete_routes(self):
        status, body = await asgi_request("POST", "/resources", {"resource_type": "document", "name": "not-markdown.txt"})
        self.assertEqual(status, 400)
        status, body = await asgi_request("POST", "/resources", {"resource_type": "project", "name": "not-supported"})
        self.assertEqual(status, 400)
        status, body = await asgi_request("GET", "/resources/missing-resource")
        self.assertEqual(status, 404)
        for method, path in (("POST", "/logs"), ("POST", "/handoffs"), ("GET", "/read/missing"), ("GET", "/find/name"), ("POST", "/projects?name=old")):
            status, _ = await asgi_request(method, path, {})
            self.assertEqual(status, 404, (method, path))

    async def test_edit_append_mode_reuses_existing_daily_log_markdown(self):
        log_path = self.storage / "storage" / "markdown" / "daily-log-legacy.md"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_bytes(b"earlier\r\nentry")
        database.add_entry(
            "daily_log_legacy", "daily_log", "Legacy daily log",
            "storage/markdown/daily-log-legacy.md",
        )
        database.index_document("daily_log_legacy", "Legacy daily log", "earlier\r\nentry")
        status, edited = await asgi_request(
            "PUT", "/resources/daily_log_legacy",
            {"mode": "append", "content": "new entry"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(edited["content"], "earlier\r\nentry\nnew entry")
        self.assertEqual(log_path.read_bytes(), b"earlier\r\nentry\nnew entry")


if __name__ == "__main__":
    unittest.main()
