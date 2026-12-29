# Setup

This page covers prerequisites, installation, configuration, and startup for Jarvis Core V0 on Windows. Commands match the repository layout as of the V0 release: `Core/`, `CoreMCP/`, and `CoreStorage/` sit side by side at the repository root.

## Prerequisites

- **Windows with PowerShell.** All commands below use PowerShell syntax.
- **CPython 3.14.6 (64-bit)**, available through the Windows Python launcher as `py -3.14`. Both components record this version in their existing `.venv` environments.
- **SQLite with FTS5.** Core uses the standard-library `sqlite3` module. The CPython build above includes FTS5. If search fails with an FTS5 error, the Python build is the first thing to check.
- **No other services.** Core needs no database server and no network access. CoreMCP needs no listening port.

Dependencies are pinned per component:

| Component | File | Packages |
| --- | --- | --- |
| Core | `Core/requirements.txt` | `fastapi==0.142.2`, `uvicorn==0.54.0`, `tzdata>=2024.1` |
| CoreMCP | `CoreMCP/requirements.txt` | `mcp==2.4.1`, `httpx==0.28.1` |

The two sets are installed into separate virtual environments and do not interfere.

## Environment setup and installation

From the repository root, create each environment once:

```powershell
# Core
Set-Location .\Core
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# CoreMCP (from the repository root)
Set-Location ..\CoreMCP
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

If a `.venv` already exists in a component folder, skip creation and only reinstall if imports fail.

## Configuration

Core has no environment configuration. All paths are derived from the code layout in `Core/storage_config.py`: data lives in the sibling `CoreStorage/` folder next to `Core/`. Do not move `CoreStorage/` relative to `Core/`.

CoreMCP reads two environment variables (`CoreMCP/config.py`):

| Variable | Default | Meaning |
| --- | --- | --- |
| `JARVIS_CORE_API_BASE_URL` | `http://127.0.0.1:8000` | Core API origin. Loopback HTTP(S) only, with no path, credentials, query, or fragment. |
| `JARVIS_CORE_API_TIMEOUT_SECONDS` | `10` | Timeout for each Core request. Must be a positive finite number. |

Non-loopback URLs are rejected at startup with a configuration error. There are no API keys or credentials anywhere in V0.

## Start Core

Core runs as a local FastAPI app. Open a PowerShell window, leave it running, and start Uvicorn:

```powershell
Set-Location C:\Path\To\JARVISv0\Core
.\.venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000
```

On startup, Core creates the standard `CoreStorage/` directories (`index/`, `storage/projects/`, `storage/markdown/`, `backups/`) and initializes the SQLite schema if needed. Existing data is kept.

Check that Core is up:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/
```

Expected result: `status` equal to `Jarvis Core is running`.

## Start and connect CoreMCP

CoreMCP does not start Core and opens no port. It is launched by an MCP host over STDIO. Start Core first, then configure the host to run the CoreMCP virtual environment's Python against `server.py`:

```json
{
  "mcpServers": {
    "jarvis-core": {
      "command": "C:\\Path\\To\\JARVISv0\\CoreMCP\\.venv\\Scripts\\python.exe",
      "args": ["C:\\Path\\To\\JARVISv0\\CoreMCP\\server.py"],
      "env": {
        "JARVIS_CORE_API_BASE_URL": "http://127.0.0.1:8000",
        "JARVIS_CORE_API_TIMEOUT_SECONDS": "10"
      }
    }
  }
}
```

Replace `C:\Path\To\JARVISv0` with the real repository path. The host owns the CoreMCP process lifecycle. Protocol messages use stdin/stdout; diagnostics go to stderr.

A project must already exist in Core before tasks can be created under it. V0 has no public project-creation route. Projects in existing `CoreStorage` data remain usable.

## Run the tests

Tests use temporary directories and a mock Core API. They never touch real `CoreStorage` data.

```powershell
# Core tests
Set-Location C:\Path\To\JARVISv0\Core
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" -v

# CoreMCP tests (run from CoreMCP/, not the repository root)
Set-Location C:\Path\To\JARVISv0\CoreMCP
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_mcp_protocol.py" -v
```

The focused STDIO subprocess test can be run on its own:

```powershell
Set-Location C:\Path\To\JARVISv0\CoreMCP
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_mcp_protocol.py" -k "stdio_subprocess" -v
```

## Common setup problems

**`py -3.14` is not found.** Install 64-bit CPython 3.14.6, or check installed versions with `py -0p`. The launcher must offer a 3.14 interpreter.

**CoreMCP reports “Core API is unavailable.”** Core is not running, or `JARVIS_CORE_API_BASE_URL` points at the wrong port. Start Core first and confirm with the `Invoke-RestMethod` check above.

**CoreMCP reports a timeout.** Core is busy or stopped mid-request. Raise `JARVIS_CORE_API_TIMEOUT_SECONDS` only after confirming Core is running.

**Startup fails with a loopback configuration error.** `JARVIS_CORE_API_BASE_URL` must be an origin such as `http://127.0.0.1:8000`. Paths (`/api`), credentials, queries, and non-loopback hosts are rejected.

**MCP tests fail to import when run from the repository root.** Run CoreMCP tests from inside `CoreMCP/`. The test file sits under `CoreMCP/tests/` and imports sibling modules from that folder.

**Search returns an FTS5 syntax error.** The query is invalid FTS5 syntax. Core returns HTTP 400 with `Invalid search query syntax`. This is a query problem, not a setup problem. See the [API reference](api-reference.md#search_core-get-searchquery).

**A folder path does not exist yet.** `CoreStorage/storage/folders/` is created on first folder creation, not at startup. This is expected.

**“Project not found” when creating a task.** `create_task` requires a project record that already exists. V0 has no public route to create projects. See [Limitations and safety](limitations-and-safety.md#deferred-capabilities).
