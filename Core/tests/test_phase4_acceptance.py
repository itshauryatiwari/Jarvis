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
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
            "method": method.upper(), "scheme": "http", "path": parsed.path,
            "raw_path": parsed.path.encode("ascii"), "query_string": parsed.query.encode("ascii"),
            "root_path": "", "headers": [(b"host", b"testserver"), (b"content-type", b"application/json")],
            "server": ("testserver", 80), "client": ("testclient", 12345),
        }, receive, send
    )
    start = next(item for item in sent if item["type"] == "http.response.start")
    content = b"".join(item.get("body", b"") for item in sent if item["type"] == "http.response.body")
    return start["status"], json.loads(content) if content else None


class Phase4AcceptanceTests(unittest.IsolatedAsyncioTestCase):
    async def test_markdown_notes_are_discoverable_and_persist_across_restart(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            storage = root / "CoreStorage"
            with patch.object(database, "DATABASE_PATH", root / "index" / "core.db"), patch.object(main, "CORE_STORAGE_ROOT", storage):
                async with main.app.router.lifespan_context(main.app):
                    status, first = await asgi_request("POST", "/resources", {"resource_type": "document", "name": "handoff.md", "content": "first handoff marker"})
                    self.assertEqual(status, 200)
                    status, second = await asgi_request("POST", "/resources", {"resource_type": "document", "name": "handoff-copy.md", "content": "second handoff marker"})
                    self.assertEqual(status, 200)
                    self.assertNotEqual(first["id"], second["id"])
                    status, updated = await asgi_request("PUT", f"/resources/{first['id']}", {"mode": "append", "content": "append-only marker"})
                    self.assertEqual(status, 200)
                    self.assertEqual(updated["content"], "first handoff marker\nappend-only marker")
                    status, results = await asgi_request("GET", "/search/append-only")
                    self.assertEqual(status, 200)
                    self.assertIn(first["id"], {item["id"] for item in results["results"]})
                    first_id, second_id = first["id"], second["id"]
                async with main.app.router.lifespan_context(main.app):
                    for resource_id, marker in ((first_id, "append-only marker"), (second_id, "second handoff marker")):
                        status, document = await asgi_request("GET", f"/resources/{resource_id}")
                        self.assertEqual(status, 200)
                        self.assertIn(marker, document["content"])
                self.assertTrue((storage / "storage" / "markdown").is_dir())
                self.assertTrue((root / "index" / "core.db").is_file())


if __name__ == "__main__":
    unittest.main()
