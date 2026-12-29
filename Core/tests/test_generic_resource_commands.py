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
