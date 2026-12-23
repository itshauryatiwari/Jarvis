# Jarvis Core V0 — Phase 0 Audit Report

> Historical snapshot (2026-10-17): this report describes the pre-migration layout and source state. Its `Core/index` and `Core/storage` locations are historical references, not the active storage configuration. Current path configuration is in `Core/storage_config.py`; migration verification is still pending.

**Audit date:** 2026-10-17  
**Scope:** Read-only baseline inspection of `C:\Users\dell\Documents\Jarvis\Core`  
**Overall result:** Core structure and current data consistency are mapped. The SQLite data layer was inspected and queried read-only. FastAPI runtime behavior and write-capable project creation could not be exercised because the configured Python runtime is inaccessible; those behaviors remain unverified.

## Executive summary

The accessible project is at `C:\Users\dell\Documents\Jarvis\Core`. It contains a small FastAPI application in `main.py`, SQLite/FTS5 helpers in `index\database.py`, one ordinary Markdown document, and two project context files, including the RPG Game context. The database opened successfully in read-only mode, returned `PRAGMA integrity_check = ok`, and contains 3 entries, 2 project records, and 3 FTS rows. Each entry maps to an existing Markdown file; all three FTS contents match their files after normalizing Windows CRLF line endings. Both project records have corresponding `project` entries with matching names and IDs. No duplicate entry or project names were found.

The source defines the expected root, search, find, read, and create-project operations. However, no FastAPI request was run: the project virtual environment cannot launch because its configured Python 3.14 executable returns **Access is denied**, and no separate `python`, `python3`, or `py` command is available. The creation path is write-capable and was deliberately not run against the real project. Therefore, code presence and database-level search results must not be mistaken for end-to-end API verification.

## 1. Project structure and important files

The project path was checked and exists at the location above. The relevant project inventory (excluding virtual-environment and bytecode-cache contents) is:

| Path | Observed purpose / contents |
|---|---|
| `Core\main.py` | FastAPI app, endpoint declarations, document lookup/read/search wrappers, project-creation function. |
| `Core\index\database.py` | SQLite path, schema initialization, entry/project CRUD helpers, FTS5 search helpers, and a direct-execution sample routine. |
| `Core\index\core.db` | Existing SQLite database; 40,960 bytes at inspection. Opened with a read-only connection for this audit. |
| `Core\storage\markdown\test.md` | Test Markdown document referenced by `doc_test_001`. |
| `Core\storage\projects\Jarvis_Core_Test\context.md` | Context file referenced by the Jarvis Core Test project record. |
| `Core\storage\projects\RPG_Game\context.md` | RPG Game project context file; inspected without modification. |
| `Core\app\` | Directory exists; no files found. |
| `Core\data\` | Directory exists; no files found. |
| `Core\.venv\` | Virtual-environment directory exists (1,717 files observed), but its launcher is unusable in this environment; details in §5. |
| `Core\__pycache__\` | One generated cache file observed. |

No project test files, README, dependency manifest (`requirements.txt` / `pyproject.toml`), or application configuration files were found in the project inventory. No `AGENTS.md` was found at the workspace root or under `Core`.

## 2. Existing implementation and data flow

### Application and API (`main.py`)

The module creates `FastAPI(title="Jarvis Core")` and sets `CORE_ROOT` to the directory containing `main.py`. It imports database operations from `index.database` and defines these functions:

- `find_document(name)` delegates to `find_entry_by_name` (lines 23–25).
- `search_core(query)` delegates to `search_index` (lines 27–29).
- `read_document(document_id)` fetches an entry, returns 404 when absent, resolves the stored location relative to `CORE_ROOT`, reads the Markdown as UTF-8, and returns its fields/content (lines 31–58).
- `create_project(name)` derives `project_<lowercase-name-with-spaces-replaced>`, checks for an existing project, writes a project record, creates a project folder and `context.md` if absent, adds an entry, indexes the file text, and returns the new project fields (lines 61–117).

Declared routes:

| Method and path | Handler | Intended behavior from source |
|---|---|---|
| `GET /` | `root` | Returns `{"status": "Jarvis Core is running"}`. |
| `POST /projects?name=...` | `create_project_endpoint` | Calls `create_project`; the scalar `name` parameter is declared as a FastAPI parameter. |
| `GET /read/{document_id}` | `read` | Reads the indexed document by ID. |
| `GET /find/{name}` | `find_and_read` | Exact-name lookup followed by document read; raises 404 if no entry is found. |
| `GET /search/{query}` | `search` | Returns the query and matching entry metadata. |

These are **source-level observations**, not runtime API test results.

### Database helpers and schema (`index/database.py`)

`DATABASE_PATH` points to `index\core.db`. `get_connection()` opens an ordinary SQLite connection. `initialize_database()` creates tables if absent; it is invoked only under `if __name__ == "__main__"` in this file, not by the FastAPI module’s visible startup path.

Observed schema:

- `entries`: `id TEXT PRIMARY KEY`, required `type`, `name`, and `location`, nullable `parent_id` and `metadata`.
- `projects`: `id TEXT PRIMARY KEY`, required `name`, `status`, and `created_at`.
- `content_search`: FTS5 virtual table with `entry_id UNINDEXED`, `name`, and `content`.

No foreign-key constraints were declared for these tables. The FTS table’s `entry_id` is not declared unique or constrained to `entries`. SQLite also has the expected internal FTS5 shadow tables. Only primary-key indexes were found on `entries` and `projects`.

Functions present in source include `add_entry`, `index_document`, `search_entries`, `get_entry`, `search_index`, `find_entry_by_name`, `create_project_record`, and `get_project`. `search_entries` and `search_index` contain duplicate search SQL; the application calls `search_index`. The `__main__` block initializes the database, inserts/replaces a sample entry, indexes the test file, and prints search results. That block was **not** run because it writes to the persistent database.

### Storage format and current records

Content is stored as UTF-8 Markdown files under `storage\markdown` and `storage\projects`. The database contains 3 `entries` rows and 2 `projects` rows. The FTS5 table contains 3 rows. The project rows observed are `Jarvis Core Test` (`project_jarvis_core_test`) and `RPG Game` (`project_rpg_game`); both are marked active. The RPG Game entry has type `project` and the location `storage/projects/RPG_Game/context.md`.

## 3. Verification results

Statuses below use **PASS**, **FAIL**, **PARTIALLY VERIFIED**, and **NOT TESTED** to distinguish observed test evidence from code inspection.

| Feature/check | Method and exact test | Observed result | Status / remaining uncertainty |
|---|---|---|---|
| Project inventory | Enumerated files and directories under `Core`, excluding `.venv` and `__pycache__` from the source inventory. | Identified the source, database, and three Markdown files listed above; `app` and `data` have no files; no test suite or dependency manifest found. | **PASS** for the inspected inventory. Hidden or generated contents excluded from the source inventory. |
| Database open and integrity | Opened `index\core.db` with Node’s built-in SQLite driver using read-only mode; ran `PRAGMA integrity_check`. | Connection succeeded; result was `ok`. | **PASS** for SQLite structural integrity at inspection time. |
| Schema inspection | Queried `sqlite_master`, `PRAGMA table_info`, `PRAGMA foreign_key_list`, and index declarations through the same read-only connection. | Confirmed the tables and columns described in §2; no foreign keys declared. | **PASS** for the schema snapshot inspected. |
| FTS search: `first` | Executed `SELECT entry_id FROM content_search WHERE content_search MATCH 'first'`. | Returned `doc_test_001`. | **PASS** for this direct database/FTS query. Does not verify HTTP routing or FastAPI serialization. |
| FTS search: `RPG` | Executed the same FTS `MATCH` query with `RPG`. | Returned `project_rpg_game`. | **PASS** for this direct database/FTS query. |
| Entry-to-FTS coverage | Compared all entry IDs to FTS `entry_id` values. | 3 entries, 3 FTS rows; no entry lacking an FTS row and no FTS row lacking an entry. FTS names match entry names. | **PASS** for current records. No uniqueness or foreign-key constraint guarantees future coverage. |
| Database project-to-entry links | Compared project IDs/names to entry IDs/types/names. | Both project rows have matching `project` entries with the same ID and name. | **PASS** for current project records. |
| Database-to-Markdown references | Resolved each stored location under `Core` and checked for an existing file. | All 3 referenced files exist inside the Core directory. The three Markdown files found under `storage` correspond to the three entries. | **PASS** for the current file set. |
| Markdown-to-FTS text consistency | Compared each disk file to its FTS `content` after normalizing Windows CRLF (`\r\n`) to LF (`\n`). | All three normalized contents matched exactly. | **PASS** after line-ending normalization. Raw byte equality is not expected because the stored text was normalized when read through Python text mode. |
| Duplicate names | Queried groups of `entries.name` and `projects.name` with count greater than one. | No duplicate names found in either table. | **PASS** for current records only. |
| `GET /` and API process | No app process was started and no HTTP client request was executed. | Python runtime is inaccessible; see §5. | **NOT TESTED**. Route exists in source only. |
| API search/find/read | No FastAPI test client or live HTTP request could be run. | The corresponding handlers and database calls are present in source. Direct FTS queries passed, but API behavior, status codes, URL encoding, and response bodies were not observed. | **NOT TESTED** at the API layer. |
| `create_project` / `POST /projects` | Not run against the real project because it writes to SQLite and Markdown/storage. An isolated Python test could not be established with the unavailable runtime. | Function and endpoint exist in source; successful end-to-end behavior is unknown. | **NOT TESTED**. Do not treat source presence as proof of correct operation. |

## 4. Consistency audit

**Current data is internally consistent in the checks performed.** The entries, project rows, FTS rows, and Markdown files reconcile one-to-one for the current dataset. The RPG Game project has a corresponding project record, matching entry, and existing `context.md`; its Markdown text matches the FTS content after newline normalization. The other project and test document reconcile in the same way. No duplicate names, missing file references, orphan FTS rows, or entries without FTS rows were observed.

The database has no declared foreign keys or cross-store constraints, so this is a snapshot check, not a guarantee that future edits will preserve consistency. `entries.parent_id` was nullable and all observed values were null. No parent-child hierarchy was demonstrated by the current records.

## 5. Known problems, risks, and environment limitations

### Verification/environment limitations

- The `.venv\Scripts\python.exe` launcher did not start: it reported that the configured base executable `C:\Users\dell\AppData\Local\Python\pythoncore-3.14-64\python.exe` was inaccessible (**Access is denied**). The virtualenv configuration specifies Python 3.14.6 and references a prior OneDrive project location in its creation command.
- No separate `python`, `python3`, or `py` command was found. The attempted runtime-discovery command was stopped after its search timed out; this does not affect the SQLite checks completed separately with Node.
- As a result, no FastAPI startup, HTTP request, Python import, or Python-level unit/integration test was executed. No test suite was present in the inspected source inventory.
- `create_project` and the direct-execution sample routine were not run because they write data. No isolated Python environment could be tested here.

### Static code risks (not exploited or runtime-verified)

1. **Project name is used to form a filesystem path without an explicit path-component validation step.** In `create_project` (especially lines 79–94), spaces are replaced, but separators and dot segments are not visibly rejected before directory creation. This creates a potential path-containment risk for crafted names. No such input was submitted.
2. **Document locations are trusted when reading.** `read_document` joins the database `location` to `CORE_ROOT` and checks only whether the result exists (lines 40–50); it does not visibly enforce that the resolved path stays under Core. Current database locations are safe and in-tree.
3. **Project creation spans multiple independent writes.** The project row is committed before file creation, then the entry and FTS writes occur later (see `create_project` and database helper commit behavior). There is no transaction covering the database and filesystem sequence, so an interruption can leave partial state.
4. **Project IDs are formed with limited normalization.** Lowercasing and replacing spaces can cause distinct display-name inputs to map to the same generated ID. Current records do not demonstrate a collision.
5. **Name lookup is exact-match and non-deterministic if names are duplicated.** `find_entry_by_name` uses `WHERE name = ?` and `fetchone()` without ordering; the current data has no duplicate names, but the schema does not impose name uniqueness.
6. **Search syntax and filesystem errors are not visibly translated to stable API errors.** Raw user search text is passed to FTS5 `MATCH`; malformed FTS expressions may raise an SQLite error. File read errors other than “not found” are also not visibly handled. These cases were not executed.
7. **Initialization is not part of visible app startup.** `initialize_database()` is called only from the direct-run block in `database.py`, and that block also writes sample data. A fresh deployment’s schema/bootstrap behavior is therefore not established by the visible FastAPI startup code.
8. **No automated test suite or dependency manifest was found.** This reduces reproducibility and prevented straightforward runtime verification in this environment.

### Git findings

The Git repository root is the parent directory `C:\Users\dell\Documents\Jarvis`; `Core` is inside it. The current branch is **`manus/phase-0-audit`**. Before creating this report, `git status --short --branch` reported only the branch header (`## manus/phase-0-audit`), with no modified or untracked items. After creating the requested deliverable, final status shows `?? outputs/`—the new untracked report artifact—and no other changes. Git initially rejected access due to its “dubious ownership” safety check; status was then read using a **command-scoped** safe-directory override. No Git configuration was changed, and no branch or history operation was performed.

## 6. Phase 0 task tracker

| Task | Status | Evidence |
|---|---|---|
| **C0.1 — Map project structure** | **Completed** | Confirmed `Core` path; inventoried source, storage, index, empty directories, and the virtualenv; checked for nested project instructions. |
| **C0.2 — Verify schema, Index, and Markdown storage** | **Completed** | Read `database.py`; inspected schema and FTS5 structure; read-only integrity and consistency checks completed for the current database/files. |
| **C0.3 — Test existing API endpoints and functions safely** | **Partially completed** | Direct read-only SQLite integrity and FTS queries passed. FastAPI HTTP endpoints and `create_project` were not executed because Python is unavailable and project creation mutates persistent data. |
| **C0.4 — Check database/Index/Markdown consistency and RPG Game** | **Completed** | Compared all current rows and paths; all three entry/FTS/file mappings reconcile, including RPG Game; no current duplicates or orphans found. |
| **C0.5 — Produce baseline report** | **Completed** | This report records implementation, observed checks, limitations, risks, and recommendations. |

## 7. Recommended next steps before Phase 1

Recommendations only; none were implemented during this audit.

1. Restore a usable, project-compatible Python runtime and verify dependencies without changing the existing Core data. Record the intended startup command and dependency versions.
2. Add or identify a repeatable test suite. Exercise root, search, find, and read against a controlled database snapshot; test creation only against an isolated temporary database and storage root.
3. Decide how database initialization and schema-version management should work for a fresh install. Avoid using the sample-writing `__main__` block as an implicit production bootstrap.
4. Define and validate project-name-to-ID/path rules, enforce storage path containment for both creation and document reads, and plan recovery/atomicity for partial project creation.
5. Decide what integrity constraints are required between `projects`, `entries`, FTS rows, and files; document how reindexing or recovery should work. Do not migrate the current database until a separate approved implementation task defines and tests the migration.
6. After the runtime is restored, capture API-level evidence before relying on any endpoint as operationally verified.

## 8. Overall conclusion

The current baseline is sufficiently understood to begin **detailed development planning**: the source layout, existing route/function declarations, current schema, FTS behavior at the database level, and all RPG Game/project/document links have been inspected. The existing records are consistent in the read-only checks performed. The overall API and the project-creation workflow are **not yet verified to work end to end**; they remain uncertain until a usable Python environment is restored and safe isolated tests are run. No Core source, database, or Markdown content was modified for this audit; only this report was created outside the `Core` project directory.
