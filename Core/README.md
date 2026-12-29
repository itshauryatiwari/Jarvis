# Jarvis Core V0

Jarvis Core V0 is a local FastAPI application backed by SQLite/FTS5 and Markdown storage. The ASGI application is `main:app` in the project root.

## Persistent storage layout

Application code stays in `Core/`. Persistent data remains in the sibling `CoreStorage/` directory at the Jarvis repository root, resolved relative to `Core/storage_config.py`:

```text
Jarvis/
├── Core/                         # application and database implementation
└── CoreStorage/
    ├── index/core.db             # SQLite database
    ├── storage/                  # Markdown resources and projects
    └── backups/                  # backup/archive area
```

The storage path constants are centralized in `storage_config.py`. FastAPI startup initializes the standard directories, and the database connection creates its `index/` parent when needed. Tests override the database path and storage root to use temporary directories; never run tests against persistent `CoreStorage/`.

## Semantic command surface

The Core exposes seven resource/search commands and retains the two existing task commands:

| Command | HTTP route | Purpose |
| --- | --- | --- |
| `create` | `POST /resources` | Create a folder or `.md` Markdown resource. Request fields: `resource_type`, `name`, optional `parent_id`, and optional initial `content` for Markdown files. |
| `read` | `GET /resources/{resource_id}` | Read a Markdown resource by stable ID, read a project's context when its indexed type is `project`, or return a recursive folder hierarchy with IDs but without loading file contents. |
| `edit` | `PUT /resources/{resource_id}` | Replace or append Markdown content using `content` and optional `mode` (`replace` by default, or `append`). Append preserves existing bytes and inserts a separating newline only when needed. |
| `rename` | `PATCH /resources/{resource_id}/name` | Rename a folder or Markdown file using its stable ID and a new `name`. |
| `move` | `PATCH /resources/{resource_id}/location` | Move a folder or Markdown file using its stable ID and destination `parent_id` (or `null` for the root location). |
| `delete` | `DELETE /resources/{resource_id}` | Delete a resource by stable ID. Folder descendants are deleted recursively; task deletion retains the existing descendant behavior. |
| `search_core` | `GET /search/{query}` | Search the existing SQLite FTS5 index. Its search behavior and response are unchanged. |
| `create_task` | `POST /projects/{project_id}/tasks` | Existing task creation command, unchanged. |
| `update_task_status` | `PUT /tasks/{task_id}/status` | Existing task status command, unchanged. |

Create supports only `folder` and `document` (`.md`) resources; it does not create projects, tasks, or non-Markdown files. Resource names are path-safe, sibling conflicts are rejected, and callers provide IDs rather than filesystem paths. Resource IDs remain stable across edit, rename, and move. Folder moves into themselves or descendants are rejected. Filesystem, SQLite entry records, and FTS5 content are updated together with rollback/recovery handling; incomplete rollback is returned as an explicit `Recovery required:` error.

The retained task commands operate on existing project records. Because `create` intentionally supports only folders and Markdown documents, the current public command surface does not create new projects; task workflows remain available for projects already present.

The former dedicated log, handoff, project-context, document-read, and resource-type deletion routes are no longer registered as HTTP interfaces. Their useful internal storage, indexing, project/task, and rollback helpers remain available where needed by Core internals and existing data.

## Runtime requirements

Use 64-bit CPython **3.14.6**, the version recorded in the existing `.venv/pyvenv.cfg`. The Python `sqlite3` module must include FTS5. Direct third-party runtime dependencies are FastAPI and Uvicorn, listed in `requirements.txt`; tests use the standard-library `unittest` runner.

## Set up on Windows PowerShell

From the repository root, change to `Core`:

```powershell
Set-Location .\Core
```

If setting up a new environment, install CPython 3.14.6 (64-bit) with the Windows Python launcher available as `py`, then create the environment and install dependencies:

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Run tests

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" -v
```

All database and storage operations in tests use temporary directories, not persistent `CoreStorage/`.

## Start the local API

```powershell
.\.venv\Scripts\python.exe -m uvicorn main:app --app-dir . --reload
```

The FastAPI lifespan initializes the configured storage directories and database. Persistent data remains in sibling `CoreStorage/`, outside `Core/`.
