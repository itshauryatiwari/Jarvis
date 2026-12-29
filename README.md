# Jarvis Core V0

Jarvis Core V0 is a local storage service for an AI assistant. It stores projects, folders, Markdown documents, and tasks. It exposes them through a small HTTP API and through MCP tools, so an MCP host such as Mind can read and change them by stable ID.

Core V0 runs on one machine. It has no user accounts, no network login, and no cloud component.

## Main components

| Component | Location | What it does |
| --- | --- | --- |
| Core | `Core/` | FastAPI HTTP API (`main:app`). Validates requests, runs the nine commands, and owns all filesystem and database writes. |
| CoreMCP | `CoreMCP/` | STDIO MCP server. It exposes the same nine commands as MCP tools and forwards each call to Core over HTTP. It never reads storage directly. |
| CoreStorage | `CoreStorage/` | Persistent data. SQLite database in `index/core.db`, Markdown files under `storage/`, and a `backups/` folder. |
| Documentation | `docs/` | Setup, API reference, architecture, limitations, and release checklist. |

## How the pieces fit together

```text
MCP host (Mind or another client)
        │  launches CoreMCP over STDIO
        ▼
CoreMCP ── HTTP (loopback only) ──► Core (FastAPI)
                                        │
                                        ├── SQLite / FTS5  (CoreStorage/index/core.db)
                                        └── Markdown files (CoreStorage/storage/)
```

Core is the only component that writes data. CoreMCP only translates MCP tool calls into HTTP requests and returns Core's responses. See [Architecture](docs/architecture.md) for the full data flow.

## Quick start

You need Python 3.14.6 (64-bit) on Windows. Full instructions, configuration, and troubleshooting are in [Setup](docs/setup.md). The short version:

```powershell
# 1. Install Core dependencies (from the repository root)
Set-Location .\Core
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 2. Start Core in its own window (leave it running)
.\.venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000

# 3. Install CoreMCP dependencies (second window, from the repository root)
Set-Location .\CoreMCP
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

CoreMCP is not started by hand. An MCP host launches `CoreMCP/server.py` over STDIO. Core must already be running. Host configuration is in [Setup](docs/setup.md#start-and-connect-coremcp).

## Documentation

- [Setup](docs/setup.md) — prerequisites, installation, configuration, startup, and common problems.
- [API reference](docs/api-reference.md) — every public Core route, the nine commands, the nine MCP tools, and error responses.
- [Architecture](docs/architecture.md) — components, storage model, data flow, and consistency handling.
- [Limitations and safety](docs/limitations-and-safety.md) — what V0 does not do, storage boundaries, destructive-operation safeguards, and backup/recovery behavior.
- [Release checklist](docs/release-checklist.md) — final V0 verification steps, split into completed, deferred, and user-side items.

Component documentation that predates this folder is kept as-is:

- [CoreMCP README](CoreMCP/README.md) — CoreMCP configuration, tool table, error handling, and test commands.
- [Core README](Core/README.md) — Core storage layout, command table, and test commands.

## Status

Core and CoreMCP test suites and a Core–MCP integration test were verified by the project owner before this documentation was written. See [Limitations and safety](docs/limitations-and-safety.md) for known limits that remain in V0.
