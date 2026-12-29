# Jarvis Core V0

Jarvis Core V0 is a local FastAPI application backed by SQLite/FTS5 and Markdown storage. The ASGI application is `main:app` in the project root.

## Persistent storage layout

Application code stays in `Core/`. Persistent data is stored in the sibling `CoreStorage/` directory at the Jarvis repository root, resolved relative to `Core/storage_config.py` (not to a hardcoded machine path):

```text
Jarvis/
├── Core/                         # application and database implementation
└── CoreStorage/
    ├── index/core.db             # SQLite database
    ├── storage/                  # Markdown and project files
    └── backups/                  # backup/archive area
```

The storage path constants are centralized in `storage_config.py`. FastAPI startup initializes the standard storage directories, and the database connection creates its `index/` parent when needed. The repository `.gitignore` excludes all of `CoreStorage/`; do not add persistent user data there to Git. Tests override both the database path and storage root to use temporary directories.

## Semantic API commands

The V0 semantic command set contains ten commands:

| Command | HTTP route |
| --- | --- |
| `search_core` | `GET /search/{query}` |
| `read_project` | `GET /projects/{project_id}/context` |
| `update_project_context` | `PUT /projects/{project_id}/context` |
| `create_project` | `POST /projects` |
| `create_task` | `POST /projects/{project_id}/tasks` |
| `update_task_status` | `PUT /tasks/{task_id}/status` |
| `append_log` | `POST /logs` |
| `save_handoff` | `POST /handoffs` |
| `read_document` | `GET /read/{document_id}` |
| `delete_resource` | `DELETE /resources` |

`append_log` accepts `entry` and an optional `project_id`. Without a project ID it appends to the global local-timezone daily log. With a project ID it appends to that project's daily log only when project logging is enabled; this setting does not affect project context or documents.

`delete_resource` accepts only `resource_type` and the resource's stable `resource_id`; it does not accept a filesystem path or SQL. Supported resource types are `project`, `task`, `document`, `handoff`, `daily_log`, and `project_daily_log`. File-backed documents are indexed as `document`; `file` is not a separate resource type. Deleting a task includes its task descendants. Deleting a project removes its indexed child resources, associated tasks, and project logs while preserving global daily logs and unrelated resources. Deleting an individual document or handoff affects only that resource; a deletion is rejected if it would break an indexed parent relationship or another resource's shared storage reference. Markdown and database/index updates use staged filesystem operations and transactional SQLite changes; incomplete rollback or post-commit cleanup is reported as requiring recovery.

## Runtime requirements

Use 64-bit CPython **3.14.6**, which is the version recorded in the existing `.venv/pyvenv.cfg`. The pinned FastAPI and Uvicorn releases require Python 3.10 or newer; 3.14.6 is the project's configured target. The Python `sqlite3` module must be built with SQLite FTS5 support because database initialization creates an FTS5 virtual table.

The only direct third-party runtime dependencies are FastAPI and Uvicorn, listed in [`requirements.txt`](requirements.txt). The application and tests otherwise use Python's standard library; the tests use `unittest`, so no separate test framework is required.

## Set up on Windows PowerShell

Open PowerShell and change to the Core project directory:

```powershell
Set-Location 'C:\Users\dell\Documents\Jarvis\Core'
```

Install CPython 3.14.6 (64-bit) with the Windows Python launcher available as `py`. Then create the virtual environment and install the project dependencies:

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

These commands invoke the virtual environment's interpreter directly; activating it is not required.

## Run the complete test suite

From the Core project directory, run this single command:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" -v
```

The suite uses Python's built-in `unittest` discovery. Database-backed tests point `index.database.DATABASE_PATH` to temporary databases. Tests that exercise storage or project creation use temporary storage roots and temporary Markdown files. They do not use the persistent `CoreStorage/` directory.

## Start the local API

From the Core project directory, run:

```powershell
.\.venv\Scripts\python.exe -m uvicorn main:app --app-dir . --reload
```

The FastAPI lifespan initializes the configured database when the application starts. Starting the app creates `CoreStorage/index/core.db` if it does not already exist. The test suite uses temporary databases and storage; do not point tests at the persistent storage directory.
