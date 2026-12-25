import json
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

    raw_path = parsed_url.path.encode("ascii")
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method.upper(),
        "scheme": "http",
        "path": unquote(parsed_url.path),
        "raw_path": raw_path,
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

    response_start = next(event for event in sent_events if event["type"] == "http.response.start")
    response_content = b"".join(
        event.get("body", b"")
        for event in sent_events
        if event["type"] == "http.response.body"
    )
    response_json = json.loads(response_content) if response_content else None
    return response_start["status"], response_json


class Phase4AcceptanceTests(unittest.IsolatedAsyncioTestCase):
    async def test_phase4_workflows_and_restart_persistence_through_api(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            temporary_root = Path(temporary_directory)
            isolated_storage = temporary_root / "CoreStorage"
            with patch.object(database, "DATABASE_PATH", temporary_root / "index" / "core.db"), patch.object(
                main, "CORE_STORAGE_ROOT", isolated_storage
            ):
                async with main.app.router.lifespan_context(main.app):
                    status, global_log = await asgi_request(
                        "POST",
                        "/logs/daily",
                        {"entry": "Global marker phase4global"},
                    )
                    self.assertEqual(status, 200)
                    self.assertEqual(global_log["type"], "daily_log")

                    status, global_read = await asgi_request(
                        "GET", f"/read/{global_log['id']}"
                    )
                    self.assertEqual(status, 200)
                    self.assertIn("phase4global", global_read["content"])

                    status, global_search = await asgi_request(
                        "GET", "/search/phase4global"
                    )
                    self.assertEqual(status, 200)
                    self.assertIn(
                        global_log["id"],
                        {result["id"] for result in global_search["results"]},
                    )

                    status, project = await asgi_request(
                        "POST", "/projects?name=Phase%204%20Acceptance"
                    )
                    self.assertEqual(status, 200)
                    project_id = project["id"]

                    status, disabled_log = await asgi_request(
                        "POST",
                        "/logs/daily",
                        {"entry": "must not write", "project_id": project_id},
                    )
                    self.assertEqual(status, 409)
                    self.assertIn("disabled", disabled_log["detail"].lower())

                    status, enabled = await asgi_request(
                        "PUT",
                        f"/projects/{project_id}/logging",
                        {"enabled": True},
                    )
                    self.assertEqual(status, 200)
                    self.assertTrue(enabled["logging_enabled"])

                    status, project_log = await asgi_request(
                        "POST",
                        "/logs/daily",
                        {"entry": "Project marker phase4project", "project_id": project_id},
                    )
                    self.assertEqual(status, 200)
                    self.assertEqual(project_log["type"], "project_daily_log")

                    status, project_read = await asgi_request(
                        "GET", f"/read/{project_log['id']}"
                    )
                    self.assertEqual(status, 200)
                    self.assertIn("phase4project", project_read["content"])

                    status, disabled_setting = await asgi_request(
                        "PUT",
                        f"/projects/{project_id}/logging",
                        {"enabled": False},
                    )
                    self.assertEqual(status, 200)
                    self.assertFalse(disabled_setting["logging_enabled"])

                    status, disabled_again = await asgi_request(
                        "POST",
                        "/logs/daily",
                        {"entry": "must remain disabled", "project_id": project_id},
                    )
                    self.assertEqual(status, 409)

                    status, handoff_one = await asgi_request(
                        "POST",
                        "/handoffs",
                        {
                            "title": "Duplicate Acceptance Handoff",
                            "content": "First handoff marker phase4alpha",
                        },
                    )
                    self.assertEqual(status, 200)
                    status, handoff_two = await asgi_request(
                        "POST",
                        "/handoffs",
                        {
                            "title": "Duplicate Acceptance Handoff",
                            "content": "Second handoff marker phase4beta",
                        },
                    )
                    self.assertEqual(status, 200)
                    self.assertNotEqual(handoff_one["id"], handoff_two["id"])
                    self.assertNotEqual(handoff_one["location"], handoff_two["location"])

                    encoded_name = quote(handoff_one["name"], safe="")
                    status, found_handoff = await asgi_request(
                        "GET", f"/find/{encoded_name}"
                    )
                    self.assertEqual(status, 200)
                    self.assertEqual(found_handoff["id"], handoff_one["id"])
                    self.assertIn("phase4alpha", found_handoff["content"])

                    for handoff, marker in (
                        (handoff_one, "phase4alpha"),
                        (handoff_two, "phase4beta"),
                    ):
                        status, handoff_read = await asgi_request(
                            "GET", f"/read/{handoff['id']}"
                        )
                        self.assertEqual(status, 200)
                        self.assertIn(marker, handoff_read["content"])
                        status, handoff_search = await asgi_request(
                            "GET", f"/search/{marker}"
                        )
                        self.assertEqual(status, 200)
                        self.assertIn(
                            handoff["id"],
                            {result["id"] for result in handoff_search["results"]},
                        )

                    global_log_id = global_log["id"]
                    project_log_id = project_log["id"]
                    handoff_one_id = handoff_one["id"]
                    handoff_two_id = handoff_two["id"]

                # A fresh application lifespan re-initializes the app over the same isolated store.
                async with main.app.router.lifespan_context(main.app):
                    for document_id, marker in (
                        (global_log_id, "phase4global"),
                        (project_log_id, "phase4project"),
                        (handoff_one_id, "phase4alpha"),
                        (handoff_two_id, "phase4beta"),
                    ):
                        status, persisted_document = await asgi_request(
                            "GET", f"/read/{document_id}"
                        )
                        self.assertEqual(status, 200)
                        self.assertIn(marker, persisted_document["content"])

                    status, disabled_after_restart = await asgi_request(
                        "POST",
                        "/logs/daily",
                        {"entry": "setting persists disabled", "project_id": project_id},
                    )
                    self.assertEqual(status, 409)

                self.assertTrue(isolated_storage.is_dir())
                self.assertTrue((temporary_root / "index" / "core.db").is_file())


if __name__ == "__main__":
    unittest.main()
