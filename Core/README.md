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
    └── backups/                  # reserved directory; no V0 backup feature
```

The storage path constants are centralized in `storage_config.py`. FastAPI startup initializes the standard directories, and the database connection creates its `index/` parent when needed. Tests override the database path and storage root to use temporary directories; never run tests against persistent `CoreStorage/`.

## Semantic command surface

The public semantic command surface contains seven resource/search commands and two task commands. Successful command responses use HTTP 200.

| Command | HTTP route | Request | HTTP 200 response |
| --- | --- | --- | --- |
| `create` | `POST /resources` | JSON: `resource_type` (`folder` or `document`), `name`, optional `parent_id`, optional `content` (default empty; non-empty folder content is rejected). Document names must end in `.md`. | `{id, type, name, location}` |
| `read` | `GET /resources/{resource_id}` | Stable resource ID in the path; no body. | Markdown resource: `{id, type, name, location, content}`. Folder: `{id, type, name, location, children}` recursively; child descriptors include IDs and locations, and Markdown contents are read separately by ID. |
| `edit` | `PUT /resources/{resource_id}` | JSON: required `content`; optional `mode` is `replace` (default) or `append`. Supports indexed Markdown resources. | `{id, type, name, location, content}` |
| `rename` | `PATCH /resources/{resource_id}/name` | JSON: `{name}`. Supports folders and document resources. | `{id, type, name, location}` |
| `move` | `PATCH /resources/{resource_id}/location` | JSON: optional `parent_id`; `null` or omission moves to the storage root. Supports folders and document resources. | `{id, type, name, location}` |
| `delete` | `DELETE /resources/{resource_id}` | Stable resource ID in the path; no body; one resource per request. | `{resource_type, resource_id}`. Supports folders, projects, tasks, documents, handoffs, and daily-log entry types. Folder and project deletion are recursive; project deletion preserves global daily logs, and task deletion includes owned descendants. |
| `search_core` | `GET /search/{query}` | Search expression in the path. | `{query, results}`; each result is `{id, type, name, location, parent_id, metadata}`. |
| `create_task` | `POST /projects/{project_id}/tasks` | Project ID in the path; JSON: required nonblank `name` (max 200), optional `description` (default empty, max 10000), optional `parent_task_id`. | `{id, project_id, name, description, status, created_at, updated_at, parent_task_id, level}`; new status is `pending`. |
| `update_task_status` | `PUT /tasks/{task_id}/status` | Task ID in the path; JSON: `status` (`pending`, `in_progress`, `blocked`, or `completed`). | `{id, project_id, name, description, status, created_at, updated_at, parent_task_id, level}` |

Request-model validation errors are returned as HTTP 400 with `{"detail":"Invalid request parameters"}`. Other controlled errors use the command's HTTP 400, 403, 404, or 409 behavior; incomplete in-process rollback is reported as HTTP 500 with a `Recovery required:` detail. Read and delete error response schemas, recursive read responses, all nine success response models, and the 400 validation status are represented in the generated OpenAPI document.

The API also retains the supporting `GET /projects/{project_id}/tasks` route for retrieving a project's tasks. It returns an array of task records using the same task response fields as the task commands; it is not an additional semantic command.

Create supports only `folder` and `document` resources; it does not create projects, tasks, or non-Markdown files. Resource names are path-safe, sibling conflicts are rejected, and callers provide IDs rather than filesystem paths. Resource IDs remain stable across edit, rename, and move. Folder moves into themselves or descendants are rejected.

`create_task` requires a project record that already exists in the SQLite `projects` table. There is no public project-creation route in V0; projects must be provisioned by an existing setup/import path or be present in existing data. The internal `create_project` helper is not a public API command.

The former dedicated log, handoff, project-context, document-read, and resource-type deletion routes are not public HTTP interfaces. Useful internal storage, indexing, project/task, and rollback helpers remain for Core internals and existing data. The retired body-based `DELETE /resources` interface is absent from OpenAPI and returns 404; deletion is available only by the stable-ID path route.

## V0 boundaries and known limitations

- Markdown files are the canonical content. SQLite `entries` stores resource identity, paths, and relationships; FTS5 is a derived discovery index.
- Normal in-process filesystem/database failures use transactional rollback and compensating operations. V0 has no durable operation journal or startup reconciliation for a hard process interruption; a crash between filesystem and database steps may leave state requiring manual recovery. Startup initializes directories and schema but does not automatically repair such divergence.
- The `CoreStorage/backups/` directory is reserved only. V0 does not provide an automated backup or restore system.
- Core does not enforce Mind-level authentication/authorization, permission levels, command restrictions, deletion confirmations, or other advanced destructive-operation safeguards. Mind owns those policy decisions; V0 routes provide Core capabilities.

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
