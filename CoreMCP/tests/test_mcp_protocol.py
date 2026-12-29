from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import sys
import threading
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit
import unittest

import httpx
from mcp import Client, StdioServerParameters
from pydantic import TypeAdapter

from config import ConfigurationError, CoreMCPConfig
from core_client import CoreAPIClient
from tools import (
    DeleteResult,
    MarkdownReadResult,
    ReadResult,
    ResourceResult,
    SearchCoreResult,
    TaskResult,
    build_server,
)


RESULT_TYPES: dict[str, Any] = {
    "create": ResourceResult,
    "read": ReadResult,
    "edit": MarkdownReadResult,
    "rename": ResourceResult,
    "move": ResourceResult,
    "delete": DeleteResult,
    "search_core": SearchCoreResult,
    "create_task": TaskResult,
    "update_task_status": TaskResult,
}


def make_protocol_client(server: Any) -> Client:
    """Use MCP's protocol client without its optional rpds-backed JSON Schema validator."""
    return Client(server, raise_exceptions=True, validate_tool_results=False)


TASK_RESPONSE = {
    "id": "task-1",
    "project_id": "project-1",
    "name": "Implement adapter",
    "description": "test task",
    "status": "pending",
    "created_at": "2026-12-29T12:00:00",
    "updated_at": "2026-12-29T12:30:00",
    "parent_task_id": "parent-1",
    "level": 1,
}


class MockCoreAPI:
    """Small loopback-only HTTP fixture; it never imports or touches CoreStorage."""

    def __init__(self) -> None:
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self) -> None:
                self._dispatch()

            def do_POST(self) -> None:
                self._dispatch()

            def do_PUT(self) -> None:
                self._dispatch()

            def do_PATCH(self) -> None:
                self._dispatch()

            def do_DELETE(self) -> None:
                self._dispatch()

            def _dispatch(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length) if length else b""
                payload = json.loads(raw) if raw else None
                route = unquote(urlsplit(self.path).path)
                with owner.lock:
                    owner.requests.append((self.command, route, payload))

                status, response = owner.respond(self.command, route, payload)
                encoded = json.dumps(response).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

            def log_message(self, _format: str, *_args: Any) -> None:
                return

        self.lock = threading.Lock()
        self.requests: list[tuple[str, str, Any]] = []
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        host, port = self.server.server_address[:2]
        self.base_url = f"http://{host}:{port}"

    def respond(self, method: str, route: str, payload: Any) -> tuple[int, Any]:
        if method == "POST" and route == "/resources":
            if payload["name"].endswith(".pdf"):
                return 400, {"detail": "Markdown file names must end in .md"}
            resource_type = payload["resource_type"]
            return 200, {
                "id": f"{resource_type}-created",
                "type": resource_type,
                "name": payload["name"],
                "location": f"storage/{payload['name']}",
            }
        if method == "GET" and route == "/resources/folder-1":
            return 200, {
                "id": "folder-1",
                "type": "folder",
                "name": "root",
                "location": "storage/folders/root",
                "children": [
                    {
                        "id": "folder-2",
                        "type": "folder",
                        "name": "nested",
                        "location": "storage/folders/root/nested",
                        "children": [
                            {
                                "id": "document-1",
                                "type": "document",
                                "name": "note.md",
                                "location": "storage/folders/root/nested/note.md",
                            }
                        ],
                    }
                ],
            }
        if method == "GET" and route == "/resources/document-1":
            return 200, {
                "id": "document-1",
                "type": "document",
                "name": "note.md",
                "location": "storage/note.md",
                "content": "Markdown body from Core",
            }
        if method == "GET" and route == "/resources/missing":
            return 404, {"detail": "Resource not found"}
        if method == "GET" and route == "/resources/recovery":
            return 500, {
                "detail": "Recovery required: index rollback failed at C:\\private\\core.db"
            }
        if method == "PUT" and route == "/resources/document-1":
            return 200, {
                "id": "document-1",
                "type": "document",
                "name": "note.md",
                "location": "storage/note.md",
                "content": payload["content"],
            }
        if method == "PATCH" and route == "/resources/document-1/name":
            return 200, {
                "id": "document-1",
                "type": "document",
                "name": payload["name"],
                "location": f"storage/{payload['name']}",
            }
        if method == "PATCH" and route == "/resources/document-1/location":
            return 200, {
                "id": "document-1",
                "type": "document",
                "name": "note.md",
                "location": "storage/moved/note.md",
            }
        if method == "DELETE" and route == "/resources/document-1":
            return 200, {
                "resource_type": "document",
                "resource_id": "document-1",
            }
        if method == "DELETE" and route == "/resources/root":
            return 409, {"detail": "Storage root cannot be deleted"}
        if method == "GET" and route == "/search/append-only":
            return 200, {
                "query": "append-only",
                "results": [
                    {
                        "id": "document-1",
                        "type": "document",
                        "name": "note.md",
                        "location": "storage/note.md",
                        "parent_id": None,
                        "metadata": None,
                    }
                ],
            }
        if method == "POST" and route == "/projects/project-1/tasks":
            return 200, {**TASK_RESPONSE, "name": payload["name"], "description": payload["description"]}
        if method == "POST" and route == "/projects/no-such-project/tasks":
            return 404, {"detail": "Project not found"}
        if method == "PUT" and route == "/tasks/task-1/status":
            return 200, {**TASK_RESPONSE, "status": payload["status"]}
        return 404, {"detail": "Mock route not found"}

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


class MCPProtocolTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.api = MockCoreAPI()
        self.core_client = CoreAPIClient(CoreMCPConfig(self.api.base_url, 2.0))
        self.mcp_server = build_server(self.core_client)

    async def asyncTearDown(self) -> None:
        await self.core_client.aclose()
        self.api.close()

    @staticmethod
    def tool_error_text(result: Any) -> str:
        return "\n".join(
            block.text for block in result.content if isinstance(getattr(block, "text", None), str)
        )

    async def test_protocol_discovers_exactly_nine_well_described_tools(self) -> None:
        async with make_protocol_client(self.mcp_server) as client:
            result = await client.list_tools()

        expected_names = {
            "create",
            "read",
            "edit",
            "rename",
            "move",
            "delete",
            "search_core",
            "create_task",
            "update_task_status",
        }
        self.assertEqual({tool.name for tool in result.tools}, expected_names)
        for tool in result.tools:
            with self.subTest(tool=tool.name):
                self.assertTrue(tool.description)
                self.assertTrue(tool.input_schema["properties"])
                self.assertEqual(tool.input_schema["type"], "object")
                self.assertIsNotNone(tool.output_schema)

        schemas = {tool.name: tool.input_schema for tool in result.tools}
        self.assertEqual(
            set(schemas["create"]["properties"]),
            {"resource_type", "name", "parent_id", "content"},
        )
        self.assertEqual(set(schemas["create"]["required"]), {"resource_type", "name"})
        self.assertEqual(
            set(schemas["edit"]["properties"]), {"resource_id", "content", "mode"}
        )
        self.assertEqual(set(schemas["edit"]["required"]), {"resource_id", "content"})
        self.assertEqual(
            set(schemas["move"]["properties"]), {"resource_id", "parent_id"}
        )
        self.assertEqual(schemas["move"]["required"], ["resource_id"])
        self.assertIn("resource_id", schemas["delete"]["required"])
        self.assertEqual(
            set(schemas["create_task"]["properties"]),
            {"project_id", "name", "description", "parent_task_id"},
        )
        self.assertEqual(
            set(schemas["create_task"]["required"]), {"project_id", "name"}
        )
        self.assertEqual(
            set(schemas["update_task_status"]["required"]), {"task_id", "status"}
        )
        self.assertEqual(set(schemas["search_core"]["required"]), {"query"})
        self.assertEqual(set(schemas["rename"]["required"]), {"resource_id", "name"})
        self.assertEqual(set(schemas["delete"]["properties"]), {"resource_id"})
        self.assertNotIn("path", str(schemas))
        self.assertNotIn("sql", str(schemas).casefold())

    async def test_all_nine_tools_forward_exact_core_routes_and_structured_results(self) -> None:
        async with make_protocol_client(self.mcp_server) as client:
            create_result = await client.call_tool(
                "create",
                {
                    "resource_type": "document",
                    "name": "note.md",
                    "parent_id": None,
                    "content": "initial",
                },
            )
            read_result = await client.call_tool("read", {"resource_id": "folder-1"})
            edit_result = await client.call_tool(
                "edit",
                {"resource_id": "document-1", "content": "appendix", "mode": "append"},
            )
            rename_result = await client.call_tool(
                "rename", {"resource_id": "document-1", "name": "renamed.md"}
            )
            move_result = await client.call_tool(
                "move", {"resource_id": "document-1", "parent_id": "folder-2"}
            )
            delete_result = await client.call_tool(
                "delete", {"resource_id": "document-1"}
            )
            search_result = await client.call_tool(
                "search_core", {"query": "append-only"}
            )
            task_result = await client.call_tool(
                "create_task",
                {
                    "project_id": "project-1",
                    "name": "Implement adapter",
                    "description": "test task",
                    "parent_task_id": "parent-1",
                },
            )
            status_result = await client.call_tool(
                "update_task_status", {"task_id": "task-1", "status": "completed"}
            )

        results = (
            create_result,
            read_result,
            edit_result,
            rename_result,
            move_result,
            delete_result,
            search_result,
            task_result,
            status_result,
        )
        self.assertTrue(all(not result.is_error for result in results))
        for tool_name, result in zip(RESULT_TYPES, results, strict=True):
            with self.subTest(result_type=tool_name):
                self.assertIsInstance(result.structured_content, dict)
                TypeAdapter(RESULT_TYPES[tool_name]).validate_python(
                    result.structured_content
                )
        self.assertEqual(create_result.structured_content["id"], "document-created")
        self.assertEqual(
            read_result.structured_content["children"][0]["children"][0]["id"],
            "document-1",
        )
        self.assertNotIn(
            "children", read_result.structured_content["children"][0]["children"][0]
        )
        self.assertEqual(edit_result.structured_content["content"], "appendix")
        self.assertEqual(rename_result.structured_content["id"], "document-1")
        self.assertEqual(rename_result.structured_content["name"], "renamed.md")
        self.assertEqual(move_result.structured_content["id"], "document-1")
        self.assertEqual(delete_result.structured_content["resource_id"], "document-1")
        self.assertEqual(search_result.structured_content["query"], "append-only")
        self.assertEqual(task_result.structured_content["parent_task_id"], "parent-1")
        self.assertEqual(task_result.structured_content["status"], "pending")
        self.assertEqual(status_result.structured_content["status"], "completed")

        expected_routes = [
            ("POST", "/resources"),
            ("GET", "/resources/folder-1"),
            ("PUT", "/resources/document-1"),
            ("PATCH", "/resources/document-1/name"),
            ("PATCH", "/resources/document-1/location"),
            ("DELETE", "/resources/document-1"),
            ("GET", "/search/append-only"),
            ("POST", "/projects/project-1/tasks"),
            ("PUT", "/tasks/task-1/status"),
        ]
        self.assertEqual(
            [(method, path) for method, path, _payload in self.api.requests],
            expected_routes,
        )
        request_payloads = [payload for _method, _path, payload in self.api.requests]
        self.assertEqual(
            request_payloads[0],
            {
                "resource_type": "document",
                "name": "note.md",
                "parent_id": None,
                "content": "initial",
            },
        )
        self.assertEqual(
            request_payloads[2], {"content": "appendix", "mode": "append"}
        )
        self.assertEqual(request_payloads[3], {"name": "renamed.md"})
        self.assertEqual(request_payloads[4], {"parent_id": "folder-2"})
        self.assertEqual(
            request_payloads[7],
            {
                "name": "Implement adapter",
                "description": "test task",
                "parent_task_id": "parent-1",
            },
        )
        self.assertEqual(request_payloads[8], {"status": "completed"})
        self.assertIsNone(request_payloads[1])
        self.assertIsNone(request_payloads[5])
        self.assertIsNone(request_payloads[6])

    async def test_core_errors_are_tool_errors_and_recovery_marker_is_preserved(self) -> None:
        async with make_protocol_client(self.mcp_server) as client:
            missing = await client.call_tool("read", {"resource_id": "missing"})
            invalid = await client.call_tool(
                "create",
                {"resource_type": "document", "name": "bad.pdf", "content": "x"},
            )
            missing_project = await client.call_tool(
                "create_task", {"project_id": "no-such-project", "name": "task"}
            )
            recovery = await client.call_tool("read", {"resource_id": "recovery"})

        self.assertTrue(missing.is_error)
        self.assertIn("HTTP 404: Resource not found", self.tool_error_text(missing))
        self.assertTrue(invalid.is_error)
        self.assertIn("HTTP 400: Markdown file names must end in .md", self.tool_error_text(invalid))
        self.assertTrue(missing_project.is_error)
        self.assertIn("HTTP 404: Project not found", self.tool_error_text(missing_project))
        self.assertTrue(recovery.is_error)
        recovery_text = self.tool_error_text(recovery)
        self.assertIn("Recovery required:", recovery_text)
        self.assertNotIn("C:\\private", recovery_text)
        self.assertIn("[path omitted]", recovery_text)

    async def test_document_read_and_root_protection_are_forwarded_to_core(self) -> None:
        async with make_protocol_client(self.mcp_server) as client:
            document = await client.call_tool(
                "read", {"resource_id": "document-1"}
            )
            root_delete = await client.call_tool("delete", {"resource_id": "root"})

        self.assertFalse(document.is_error)
        self.assertEqual(
            document.structured_content["content"], "Markdown body from Core"
        )
        self.assertTrue(root_delete.is_error)
        self.assertIn("HTTP 409: Storage root cannot be deleted", self.tool_error_text(root_delete))
        self.assertIn(
            ("DELETE", "/resources/root"),
            [(method, route) for method, route, _payload in self.api.requests],
        )

    async def test_mcp_rejects_invalid_schema_arguments_before_core_request(self) -> None:
        before = len(self.api.requests)
        async with make_protocol_client(self.mcp_server) as client:
            invalid_enum = await client.call_tool(
                "create", {"resource_type": "project", "name": "not-a-tool"}
            )
            missing_required = await client.call_tool("read", {})
            invalid_status = await client.call_tool(
                "update_task_status", {"task_id": "task-1", "status": "done"}
            )

        self.assertTrue(invalid_enum.is_error)
        self.assertTrue(missing_required.is_error)
        self.assertTrue(invalid_status.is_error)
        self.assertEqual(len(self.api.requests), before)

    async def test_unavailable_core_returns_actionable_tool_error(self) -> None:
        def refuse_connection(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError(
                "Connection refused by deterministic test transport", request=request
            )

        unavailable_client = CoreAPIClient(
            CoreMCPConfig("http://127.0.0.1:8000", 0.5),
            transport=httpx.MockTransport(refuse_connection),
        )
        unavailable_server = build_server(unavailable_client)
        try:
            async with make_protocol_client(unavailable_server) as client:
                result = await client.call_tool("read", {"resource_id": "resource-1"})
            self.assertTrue(result.is_error)
            text = self.tool_error_text(result)
            self.assertIn("Core API is unavailable", text)
            self.assertIn("Start Core API separately", text)
        finally:
            await unavailable_client.aclose()

    async def test_stdio_subprocess_speaks_protocol_without_stdout_diagnostics(self) -> None:
        server_script = Path(__file__).resolve().parents[1] / "server.py"
        parameters = StdioServerParameters(
            command=sys.executable,
            args=[str(server_script)],
            env={"JARVIS_CORE_API_BASE_URL": self.api.base_url},
        )
        async with make_protocol_client(parameters) as client:
            listed = await client.list_tools()
            response = await client.call_tool(
                "search_core", {"query": "append-only"}
            )

        self.assertEqual(len(listed.tools), 9)
        self.assertFalse(response.is_error)
        self.assertEqual(response.structured_content["query"], "append-only")
        TypeAdapter(SearchCoreResult).validate_python(response.structured_content)
        self.assertIn(
            ("GET", "/search/append-only"),
            [(method, route) for method, route, _payload in self.api.requests],
        )


class ConfigurationTests(unittest.TestCase):
    def test_only_loopback_api_origins_are_accepted(self) -> None:
        self.assertEqual(
            CoreMCPConfig("http://localhost:8000").core_api_base_url,
            "http://localhost:8000",
        )
        self.assertEqual(
            CoreMCPConfig("http://[::1]:8000/").core_api_base_url,
            "http://[::1]:8000",
        )
        for value in (
            "https://example.com",
            "http://127.0.0.1:8000/api",
            "http://user:pass@127.0.0.1:8000",
        ):
            with self.subTest(value=value):
                with self.assertRaises(ConfigurationError):
                    CoreMCPConfig(value)

    def test_timeout_must_be_positive_and_finite(self) -> None:
        for value in (0, -1, float("inf"), float("nan")):
            with self.subTest(value=value):
                with self.assertRaises(ConfigurationError):
                    CoreMCPConfig(request_timeout_seconds=value)


if __name__ == "__main__":
    unittest.main()
