# Limitations and safety

This page records what Jarvis Core V0 actually does and does not do. Every statement below matches the implemented code in `Core/main.py`, `Core/index/database.py`, and `CoreMCP/`. Deferred items are listed as deferred, not as features.

## Actual capabilities

V0 provides nine commands (seven resource/search, two task) through both HTTP and MCP. Core stores Markdown content in files, identity and relationships in SQLite, and a derived FTS5 index for search. Details are in the [API reference](api-reference.md) and [Architecture](architecture.md).

## Limitations

**Localhost only.** CoreMCP accepts only loopback Core URLs. Core itself binds wherever Uvicorn is told to bind; the documented setup uses `127.0.0.1`. Do not expose Core on a shared network without adding access control first.

**No authentication or authorization.** V0 has no users, tokens, permission levels, or per-command restrictions. Any process that can reach the Core port or launch CoreMCP can use every command, including `delete`. Policy decisions such as confirmations for destructive calls belong to the MCP host (Mind), not to Core.

**No project creation over the API.** `create_task` requires an existing project record. There is no public route or MCP tool to create projects. The internal `create_project` helper exists for setup, migration, and tests only.

**No public log, handoff, or project-context commands.** Daily-log append, handoff save, and project-context update exist as internal helpers in `Core/main.py`. They are not HTTP routes and not MCP tools in V0. Existing indexed logs and handoffs remain readable through `read` and findable through `search_core`.

**Crash consistency is best-effort.** Normal in-process failures roll back cleanly. A hard process kill between a filesystem step and its database commit can leave a file and the index out of sync. Startup initializes directories and schema; it does not reconcile divergence. Manual inspection is required in that case. See [Backup, recovery, and rollback](#backup-recovery-and-rollback).

**Single-machine assumptions.** Path handling assumes a local filesystem and Windows naming rules (reserved device names are rejected). Concurrent writers are serialized by SQLite transactions and per-path locks for daily logs, but V0 is not designed for multi-process or multi-machine sharing of one `CoreStorage`.

**Search is FTS5 syntax.** `search_core` passes the query to SQLite FTS5 `MATCH`. Malformed expressions return HTTP 400. Search covers names and Markdown content only; tasks are not indexed.

## Storage boundaries and destructive-operation safeguards

Core treats `CoreStorage/` as the only writable root. Safeguards in the code:

- Every stored `location` is resolved under `CoreStorage/`. Traversal (`..`), absolute paths outside the root, and drive-qualified escapes are rejected with 403.
- Deletion refuses to follow symlinked or junctioned parent directories.
- Folder deletion verifies that on-disk contents exactly match indexed descendants. Unindexed files block the delete with 409 instead of being silently removed.
- Project deletion preserves global daily logs even when they live inside the project directory tree.
- The storage root itself cannot be deleted.
- Moves that target a folder's own descendant are rejected.
- Sibling name conflicts are rejected on create, rename, and move (409).

These safeguards protect data integrity. They are not a permission system. A caller with API access can still delete any single resource by ID, recursively for folders and projects. Hosts that need confirmation prompts must implement them above CoreMCP.

## Backup, recovery, and rollback

**Backup:** `CoreStorage/backups/` exists as a reserved directory. V0 provides no automated backup or restore command. Back up `CoreStorage/` (database plus Markdown files) with your own tools if you need point-in-time copies.

**Rollback (normal failures):** Write operations pair filesystem changes with database transactions and run compensating actions on failure: restore prior file text, remove a newly created file, move a staged deletion back, or relocate a moved resource back. Successful rollback returns the operation's normal error (400/403/404/409/500 as appropriate).

**Recovery required:** If a rollback or staged cleanup itself fails, Core returns HTTP 500 with a detail starting `Recovery required:`. Through MCP, that marker is preserved (with paths redacted) so the caller knows the state needs manual inspection. A recovery-required result means the file/index pairing may be inconsistent.

**What V0 does not do:** there is no durable operation journal and no startup reconciliation. After a hard interruption, check that indexed files exist and that contents match expectations before continuing to write. The `backups/` folder may hold older snapshots created outside V0; treat them as manual artifacts, not as a restore mechanism.

## Deferred capabilities

The following are **not** implemented in V0 and are not exposed through the API or MCP:

- Project creation, project-context editing, and project logging toggles over HTTP/MCP.
- Daily-log append and handoff save over HTTP/MCP.
- Find-by-name lookup over HTTP/MCP.
- Automated backup, restore, and startup repair.
- Authentication, authorization, and destructive-operation confirmation policy.
- Mind, Vera, model integration, or any MCP host behavior. CoreMCP is only an adapter.

Internal helpers for several deferred items already exist in Core and are covered by Core's own tests. Exposing them later should reuse those helpers rather than duplicating logic.

## Error behavior worth knowing

- Invalid request fields return HTTP 400 `Invalid request parameters`. Unknown JSON fields are rejected.
- Through MCP, Core errors arrive as tool errors with the HTTP status and a safe detail. Internal 5xx details are generalized, except `Recovery required:` messages.
- Absolute paths are redacted from MCP error text (`[path omitted]`).
- If Core is down, CoreMCP tools fail with an “unavailable” message instead of returning partial success.
