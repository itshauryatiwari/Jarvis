# Jarvis Core MCP

Jarvis Core MCP is a local, STDIO-only Model Context Protocol adapter for the existing Jarvis Core V0 HTTP API. It exposes exactly the nine semantic Core commands as MCP tools. It does not replace Core, create a second storage layer, or access `CoreStorage/` directly.

## Architecture

```text
Mind or another MCP host
        │ launches this process and speaks MCP over STDIO
        ▼
CoreMCP (official MCP Python SDK)
        │ HTTP requests to the configured loopback API
        ▼
Jarvis Core FastAPI ── SQLite / FTS5 / Markdown in CoreStorage
```

Core remains responsible for validation, resource operations, task rules, filesystem and database consistency, and search. CoreMCP only validates MCP input schemas, forwards fixed HTTP routes, and returns Core responses. No server port is opened by CoreMCP, and it never starts or modifies the Core API process.

## Dependencies and installation

The MCP server uses the official `mcp` Python SDK **2.4.1** (stable; supports Python 3.11–3.15, including the project's CPython 3.14.6) and `httpx` **0.28.1**. These dependencies are isolated from `Core/requirements.txt`.

From PowerShell:

```powershell
Set-Location C:\Path\To\Jarvis\CoreMCP
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Use the existing Core environment and dependencies independently. From `CoreMCP/`, the API may be started in a separate PowerShell window with:

```powershell
Set-Location ..\Core
.\.venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000
```

CoreMCP does not start Core automatically. Start Core first. The default MCP client target is `http://127.0.0.1:8000`.

## Configuration

Configuration is read from environment variables:

| Variable | Default | Meaning |
|---|---|---|
| `JARVIS_CORE_API_BASE_URL` | `http://127.0.0.1:8000` | Core API origin. HTTP(S) loopback addresses only; no URL path, credentials, query, or fragment. |
| `JARVIS_CORE_API_TIMEOUT_SECONDS` | `10` | Positive finite timeout for each Core request. |

The MCP process is launched over STDIO. Its Core API URL must be a loopback URL; redirects and proxy environment settings are not followed. There are no API keys or credentials in the implementation.

## Start from an MCP host

Start the Core API separately, then configure the MCP host to launch the server process. Example host configuration (replace the two executable/script placeholders with paths on the machine):

```json
{
  "mcpServers": {
    "jarvis-core": {
      "command": "C:\\Path\\To\\Jarvis\\CoreMCP\\.venv\\Scripts\\python.exe",
      "args": ["C:\\Path\\To\\Jarvis\\CoreMCP\\server.py"],
      "env": {
        "JARVIS_CORE_API_BASE_URL": "http://127.0.0.1:8000",
        "JARVIS_CORE_API_TIMEOUT_SECONDS": "10"
      }
    }
  }
}
```

The host owns the process lifecycle. MCP protocol messages use standard input/output; diagnostics are directed to standard error. CoreMCP has no HTTP/SSE listener.

## Available tools

| Tool | Arguments | Behavior / result |
|---|---|---|
| `create` | `resource_type` (`folder` or `document`), `name`, optional `parent_id`, optional `content` | Creates a folder or Markdown document through `POST /resources`; returns `{id, type, name, location}`. |
| `read` | `resource_id` | Calls `GET /resources/{resource_id}`; returns Markdown details and content, or a complete recursive folder tree. |
| `edit` | `resource_id`, `content`, optional `mode` (`replace` or `append`) | Calls `PUT /resources/{resource_id}`; returns the updated Markdown record and content. |
| `rename` | `resource_id`, `name` | Calls `PATCH /resources/{resource_id}/name`; returns the updated resource descriptor. IDs remain stable. |
| `move` | `resource_id`, optional `parent_id` | Calls `PATCH /resources/{resource_id}/location`; `null` or omission moves to the storage root. Returns the updated descriptor. |
| `delete` | `resource_id` | Calls `DELETE /resources/{resource_id}` for one stable ID; returns `{resource_type, resource_id}`. Core applies its recursive deletion and storage-root protections. |
| `search_core` | `query` | Calls `GET /search/{query}`; returns `{query, results}` from Core's existing search index. |
| `create_task` | `project_id`, `name`, optional `description`, optional `parent_task_id` | Calls `POST /projects/{project_id}/tasks`; task names are limited to 200 characters, descriptions to 10,000, and parent tasks must belong to the project. Project must already exist. |
| `update_task_status` | `task_id`, `status` (`pending`, `in_progress`, `blocked`, `completed`) | Calls `PUT /tasks/{task_id}/status`; returns the updated task record. |

Input schemas preserve Core's field names, types, optional values, and task validation constraints. Core remains authoritative for all business validation and command behavior. Auxiliary Core API routes are intentionally not exposed as MCP tools.

## Error handling

Invalid tool arguments are rejected against the MCP schema before the API call. Core HTTP errors become MCP tool errors with the HTTP status and safe detail, such as a not-found or validation message; tool callers receive `is_error=true`, not a false success payload. Internal Core 5xx details are generalized, except the established `Recovery required:` marker, which is preserved. Absolute paths in forwarded details are redacted. Connection failures and timeouts advise the host to start Core or verify the relevant environment variable. Unexpected response formats are reported without forwarding response bodies or internal traces.

## Tests

The isolated tests use a temporary, test-controlled HTTP API and the official SDK client. They do not import Core internals, run Jarvis, or touch `CoreStorage/`. Tests cover in-memory MCP protocol discovery/invocation, all nine route mappings and payloads, recursive reads, structured results, tool schema validation, API errors, unavailable Core API, and an SDK-launched STDIO subprocess. The client uses the SDK's documented `validate_tool_results=False` option to avoid loading its optional `jsonschema`/`rpds` validator, which is blocked by Windows Application Control on some machines. Tests still assert the published tool schemas and validate each structured result against its declared Pydantic/TypedDict result contract.

From PowerShell:

```powershell
Set-Location C:\Path\To\Jarvis\CoreMCP
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_mcp_protocol.py" -v
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_mcp_protocol.py" -k "stdio_subprocess" -v
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Run the focused STDIO case from `CoreMCP/` with the discovery command above; invoking `test_mcp_protocol` as a top-level module from the project root will not find the module because the test file is under `tests/`.

## Known limitations

- Core API must already be running locally and is trusted to enforce its existing behavior. CoreMCP does not supply authentication or Mind-owned authorization/confirmation policy.
- CoreMCP intentionally accepts only loopback Core API endpoints and exposes only STDIO.
- Core's existing V0 limitations, including hard-interruption recovery and backup/restore scope, are unchanged.
- This component is an adapter only; it does not implement Mind, Vera, an AI model, or an MCP host.
