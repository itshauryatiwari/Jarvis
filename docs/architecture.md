# Architecture

Jarvis Core V0 has three parts: Core (the HTTP API and storage owner), CoreStorage (the data), and CoreMCP (an MCP adapter in front of Core). This page explains what each part owns and how a request moves through them.

## Components

```text
┌─────────────────────────────┐
│ MCP host (Mind or client)   │  launches process, speaks MCP over STDIO
└──────────────┬──────────────┘
               │ STDIO (stdin/stdout)
┌──────────────▼──────────────┐
│ CoreMCP                     │  nine MCP tools → fixed HTTP calls
│ server.py / tools.py        │
│ core_client.py (httpx)      │
└──────────────┬──────────────┘
               │ HTTP, loopback only (127.0.0.1:8000)
┌──────────────▼──────────────┐
│ Core (FastAPI, main:app)    │  validation, commands, consistency
│ main.py + index/database.py │
└──────┬────────────────┬─────┘
       │                │
┌──────▼───────┐ ┌──────▼───────────────┐
│ SQLite/FTS5  │ │ Markdown files       │
│ index/core.db│ │ storage/**.md        │
└──────────────┘ └──────────────────────┘
        both under CoreStorage/
```

### Core

Core is a FastAPI application (`Core/main.py`, served as `main:app`). It owns validation, the nine commands, and every write to disk or database. Supporting modules:

- `Core/storage_config.py` — canonical paths. `CORE_STORAGE_ROOT` resolves to the sibling `CoreStorage/` folder. It also defines the `Asia/Kolkata` timezone used for daily-log timestamps.
- `Core/index/database.py` — SQLite access: schema initialization, entries, projects, tasks, FTS5 search, and transactional helpers that pair a database change with a filesystem change.
- `Core/main.py` — request/response models, route handlers, path-safety checks, and rollback logic.

On startup, the FastAPI lifespan creates the standard directories and initializes the schema. Startup does not scan storage or repair divergence between files and index.

### CoreStorage

CoreStorage holds all persistent state and no code (except an old backup snapshot under `backups/`).

```text
CoreStorage/
├── index/
│   └── core.db            SQLite database
├── storage/
│   ├── projects/<name>/   context.md, plus logs/ for project daily logs
│   ├── markdown/          documents, handoffs, global daily logs
│   └── folders/           folder/document trees (created on first use)
└── backups/               reserved; no automated backup feature in V0
```

### CoreMCP

CoreMCP is a STDIO-only MCP server built on the official MCP Python SDK (`CoreMCP/server.py`). It exposes exactly nine tools. Each tool calls one fixed Core HTTP route through `CoreMCP/core_client.py` and returns Core's JSON response as `structured_content`.

CoreMCP starts no server of its own and never starts Core. The MCP host launches it, and Core must already be running. Its only configuration is the Core base URL and request timeout (see [Setup](setup.md#configuration)).

## Storage model

Markdown files are the canonical content. SQLite stores identity and relationships, and FTS5 holds a derived copy of names and content for search.

| Store | Contents | Role |
| --- | --- | --- |
| Markdown files | Document, project context, handoff, and log text | Canonical content. `read` returns file text. |
| `entries` table | `id, type, name, location, parent_id, metadata` | One row per indexed resource. `location` is the path relative to `CoreStorage/`. |
| `projects` table | `id, name, status, created_at, logging_enabled` | Project records. Tasks reference projects by foreign key. |
| `tasks` table | `id, project_id, parent_task_id, name, description, status, created_at, updated_at` | Tasks with optional nesting. Status is one of `pending`, `in_progress`, `blocked`, `completed`. |
| `content_search` (FTS5) | `entry_id, name, content` | Full-text index over names and Markdown content. `search_core` joins it back to `entries`. |

Entry types in the index include `project`, `folder`, `document`, `handoff`, `daily_log`, and `project_daily_log`. Tasks live in their own table and are not FTS-indexed.

Resource IDs are stable. `project_<slug>` IDs come from project names. Folder and document IDs use a type prefix plus a UUID hex suffix. Task IDs use `task_` plus a UUID hex suffix. Handoff IDs embed a UUID. Daily-log IDs encode the date.

## Data flow

A typical MCP call moves through four layers:

```text
1. Host sends tools/call ──► CoreMCP validates arguments against the tool schema
2. CoreMCP sends one HTTP request to the fixed Core route
3. Core validates, then writes file + index inside one database transaction
4. Core returns JSON ──► CoreMCP returns it as structured_content
```

Step 3 is where consistency is handled. Write operations that touch both a file and the index run the filesystem change inside a `BEGIN IMMEDIATE` transaction, so the database lock serializes writers. If the database step fails after the file changed, Core runs a compensating rollback (restore old text, remove the new file, or move a staged path back). If rollback itself fails, Core raises a recovery-required error instead of pretending success.

Deletion is the most involved case. Core stages files by renaming them to temporary sibling names, deletes the database rows, and only then removes the staged files. A failure before commit restores the staged paths. Folder deletion also verifies that physical contents match the index before staging, so unindexed files block the delete.

Search is read-only: an FTS5 `MATCH` over `content_search`, joined to `entries` for descriptors. A bare hyphenated term such as `append-only` is quoted first, because unquoted FTS5 treats the hyphen as syntax.

## Why CoreMCP goes through the API

CoreMCP could read `CoreStorage/` directly. It does not, for three reasons that follow from the code:

1. **One writer.** Core owns validation, path safety, transactions, and rollback. A second writer would need the same logic and could corrupt the file/index pairing.
2. **One contract.** The HTTP API is the tested surface. CoreMCP forwards fixed routes and returns responses unchanged, so MCP behavior cannot drift from API behavior.
3. **No storage knowledge.** CoreMCP holds no paths, schemas, or SQL. It cannot break storage invariants even if its tool layer changes.

The cost is real: Core must be running before CoreMCP can serve any call, and every call pays an HTTP round trip on loopback. V0 accepts that cost. See [Limitations and safety](limitations-and-safety.md) for the operational consequences.

## Security boundaries in the architecture

- CoreMCP accepts only loopback Core URLs and follows no redirects.
- Core resolves every stored location under `CoreStorage/` and rejects traversal, absolute escapes, and symlink parents on deletion paths.
- Callers use stable IDs. No public route accepts a filesystem path from the caller.

These are local-machine safeguards. V0 has no authentication or authorization; see [Limitations and safety](limitations-and-safety.md#storage-boundaries-and-destructive-operation-safeguards).
