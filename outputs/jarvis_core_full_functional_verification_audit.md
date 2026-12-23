# Jarvis Core V0 — Full Functional Verification Audit

> Historical snapshot (2026-10-17): this report describes the pre-migration layout and implementation state. Its `Core/index` and `Core/storage` paths are historical references, not the active storage configuration. Current path configuration is in `Core/storage_config.py`; migration verification is still pending.

**Audit date:** 2026-10-17  
**Core path:** `C:\Users\dell\Documents\Jarvis\Core`  
**Method:** Static source inspection; read-only examination of the real Core database; write/edge-case SQL probes against an isolated copy only. No Core source, configuration, real database, or Markdown content was changed.

## Overall readiness: INCONCLUSIVE — not demonstrated ready

The SQLite file is readable and structurally sound, current records and FTS entries reconcile with the Markdown files, and isolated-copy SQL probes confirm persistence across database reopen. However, the Python runtime could not launch because the configured base executable path returns **Access is denied**. Therefore the FastAPI app, Python database helpers, all HTTP routes, and the actual project-creation workflow could not be executed. Several requested capabilities (context update, tasks, daily logs, handoffs) are absent from the inspected Core source and storage inventory. The referenced “V0 Core API Commands” specification was not found in the available repository, so exact requirement-by-requirement compliance cannot be determined.

**Do not treat Core V0 as verified or complete.** The available evidence supports a consistent current data snapshot, not a verified running application.

## 1. Scope, safety, and evidence conventions

- Inspected `main.py`, `index\database.py`, the existing Core database, all Markdown files under `storage`, and the prior Phase 0 report.
- Real `index\core.db` was opened read-only for the audit. Write-oriented edge cases and restart probes used the disposable copy `C:\Users\dell\Documents\Jarvis\.work\functional-verification\core-audit-copy.db` only.
- No API server was started; no package was installed; no permissions, environment variables, source, database, or Markdown content was changed.
- The disposable database copy includes synthetic audit rows and is not an authoritative Core database.

Statuses mean:

- **PASS** — the stated check was actually executed and observed to succeed.
- **FAIL** — the stated check was executed and observed to fail.
- **BLOCKED** — the feature/test could not be executed in this environment; code presence is not a pass.
- **NOT IMPLEMENTED** — the capability was absent in the inspected Core source/API/storage inventory. This is not a claim that no external, unprovided implementation exists.

## 2. Runtime and dependency verification

| Test name | Status | What was actually executed | Evidence / observed result | Issue and V0 readiness impact |
|---|---|---|---|---|
| Python command availability | **FAIL** | Queried command discovery for `python`, `python3`, and `py`. | None was found on PATH. | No usable global Python command was available to run the application. Blocks runtime and API verification. |
| Virtualenv Python launcher | **FAIL** | Attempted to invoke `Core\.venv\Scripts\python.exe` with `--version` / `-B -c ...`. | It reported `did not find executable at 'C:\Users\dell\AppData\Local\Python\pythoncore-3.14-64\python.exe': Access is denied.` | Core cannot be launched with this environment as configured. This is a runtime blocker, not a code-level proof that the app itself is broken. |
| Root cause investigation | **BLOCKED** | Read `.venv\pyvenv.cfg`; checked the configured base executable path and attempted metadata/ACL access without changing permissions. | The virtualenv is configured for Python **3.14.6**, with `home` and `executable` pointing to `C:\Users\dell\AppData\Local\Python\pythoncore-3.14-64\python.exe`; access to that target path returned **Access is denied**. The virtualenv launcher itself is present (255,200 bytes; `ReparsePoint` attribute). | The immediate cause is an inaccessible configured base-Python path. It is **not established** whether the target is absent, ACL-restricted, or blocked by an execution policy because querying its metadata was also denied. No permission was changed. Safe options: have the authorized device owner inspect/restore access to that Python installation, or choose/authorize a supported Python environment and recreate a separate venv outside Core. Do not repair or replace it without authorization. |
| Installed dependency metadata | **BLOCKED** | Listed matching `.dist-info` directories under `.venv\Lib\site-packages`; no Python import was possible. | Metadata directories observed: FastAPI 0.142.2, Starlette 1.7.0, Uvicorn 0.54.0, Pydantic 2.13.5, AnyIO 4.15.1. | Presence of metadata does not prove compatible or importable packages. `pytest` and `httpx` metadata were not observed in the filtered list. No manifest/lock file was found to establish intended versions. |
| FastAPI import and app startup | **BLOCKED** | Not run: no functioning Python interpreter available. | `main.py` statically defines `FastAPI(title="Jarvis Core")`; no process/listener was started. | Whether Core can start is unverified. This is a release-blocking verification gap. |
| Real DB initialization behavior | **BLOCKED** | Did not run `initialize_database()` because Python was unavailable and the direct-run block also inserts/replaces and indexes a persistent sample record. | Source places initialization in `database.py`’s `__main__` block; `main.py` shows no startup initialization hook. | Fresh-database startup is unverified and may lack required tables unless a separate initialization step is performed. Do not run the sample block against production data. |

## 3. API endpoint verification matrix

`main.py` declares five routes. No live HTTP request or FastAPI TestClient request was executed. The code behavior below is static source inspection only.

| Test name | Status | What was actually executed | Evidence / observed result | Issue and V0 readiness impact |
|---|---|---|---|---|
| `GET /` — valid request | **BLOCKED** | No HTTP request; inspected handler at `main.py:119–121`. | Handler returns `{"status": "Jarvis Core is running"}` in source. | Response and server availability unverified. |
| `GET /` — invalid method/path behavior | **BLOCKED** | No HTTP request. | FastAPI default routing behavior is not proven for this app configuration. | Not a bespoke route but expected routing behavior remains untested. |
| `POST /projects?name=...` — valid name | **BLOCKED** | No API call and no Python invocation of `create_project`; static inspection at `main.py:61–117,124–126`. | Function writes the project row, creates a folder/context file, adds an entry, then indexes content. | Core creation path not end-to-end tested. Actual operation mutates persistent data; it must be exercised only with a properly isolated app/database/storage copy. |
| `POST /projects` — missing/empty/invalid name | **BLOCKED** | No requests with omitted, empty, whitespace, separator, dot-segment, or other malformed values. | Source has no visible name validation. FastAPI binding and resulting error codes were not observed. | Invalid input handling and path safety are unverified; potential data/path risk. |
| `POST /projects` — duplicate project name | **BLOCKED** | No API request. A separate isolated schema probe tested whether duplicate *display names* can be inserted directly. | Source checks `get_project(project_id)` and intends to raise HTTP 409 for an existing derived ID (`main.py:61–68`). API behavior was not exercised. Schema probe found no unique constraint on project `name`. | Duplicate request behavior, normalization collisions, and exact status response remain unverified. |
| `GET /read/{document_id}` — existing ID | **BLOCKED** | No HTTP request or Python `read_document` call. | Static code retrieves an entry and reads `CORE_ROOT / location` as UTF-8 (`main.py:31–58`). | Actual response body, file handling, and route parameter behavior remain unverified. |
| `GET /read/{document_id}` — missing/malformed ID | **BLOCKED** | No API request. In the isolated database copy, queried `entries` for a nonexistent ID using the same key lookup shape. | Isolated SQL returned no row for `audit_missing_id`; source intends HTTP 404 if `get_entry` returns `None`. | Database absence behavior is observed; API 404 and malformed path behavior are not. |
| `GET /read/{document_id}` — indexed row with missing file | **BLOCKED** | No API request and no fault injection into the app’s file-read sequence. | Source intends 404 if the file path does not exist (`main.py:44–48`); other I/O errors have no visible handling. | Error response and missing-file handling unverified. |
| `GET /read/{document_id}` — unsafe stored location | **BLOCKED** | No test row was passed to the Python route. | Static inspection shows a join with `CORE_ROOT` and an existence check, but no visible resolved-path containment check (`main.py:40–50`). | Potential path traversal/read risk; not runtime exploited. Must be resolved/tested before exposing untrusted locations. |
| `GET /find/{name}` — known exact name | **BLOCKED** | No API request or Python function call. | `find_document` delegates to exact equality lookup; route then calls `read_document` (`main.py:23–25,134–144`). | Function and file-read behavior unverified end-to-end. |
| `GET /find/{name}` — missing/duplicate name | **BLOCKED** | No API request. In an isolated DB copy, insertion of an entry with an already-used display name succeeded, confirming the schema allows duplicates. | `find_entry_by_name` uses `WHERE name = ?` plus `fetchone()` with no ordering (`database.py:161–175`). | Which duplicate gets selected is undefined; API 404/response behavior unverified. |
| `GET /search/{query}` — valid query | **BLOCKED** | Direct `content_search MATCH` queries were run in the isolated copy for `first` and `RPG`; no HTTP call was made. | `first` returned `doc_test_001`; `RPG` returned `project_rpg_game`. Source endpoint serializes matching row fields (`main.py:147–164`). | FTS query works at the SQLite layer for these strings, but route execution/serialization remains unverified. |
| `GET /search/{query}` — malformed FTS query | **BLOCKED** | The API request was not run; the raw `MATCH` probe with query `"` was run against the isolated DB copy. | The isolated SQLite query raised `unterminated string`. No API error handling is visible around `search_index`. | Malformed search may escape as an unhandled server error; actual HTTP response/status was not observed. Readiness risk. |
| `GET /search/{query}` — empty/encoded/special query | **BLOCKED** | No HTTP request with empty, URL-encoded, or special-character inputs. | No input validation or query error mapping is visible in `main.py`. | URL decoding, empty results, and errors are unverified. |

## 4. Project, document, and search feature verification

| Test name | Status | What was actually executed | Evidence / observed result | Issue and V0 readiness impact |
|---|---|---|---|---|
| Existing project records and lookup | **PASS** | Read-only SQLite queries on the real DB enumerated projects; isolated copy queried a nonexistent ID. | Two project records exist: `project_jarvis_core_test` and `project_rpg_game`. Both have matching `project` entries and names. Missing-ID SQL lookup returned no row. | Current records are consistent; `get_project` Python helper and any external retrieval contract were not executed. There is no project retrieval HTTP route in `main.py`. |
| Project creation workflow | **BLOCKED** | Not run against real Core; not run via Python in an isolated clone because interpreter inaccessible. | Source sequence spans `create_project_record`, filesystem creation, `add_entry`, and `index_document` (`main.py:61–117`). | Successful create, duplicate response, idempotence, failure rollback, and file creation remain unverified. |
| Document lookup by exact name | **BLOCKED** | Read-only consistency queries showed current entry names and links; no Python helper execution. | `Test Document`, `Jarvis Core Test`, and `RPG Game` are present as current entries. | The SQL helper’s exact lookup semantics and API behavior were not exercised. |
| Document retrieval by ID | **BLOCKED** | Compared all DB entry locations to existing Markdown files, without calling `read_document`. | All three entry locations point to existing Markdown files within Core. | Existence does not prove Python file-read, encoding, error, or HTTP serialization behavior. |
| Search through Python/API | **BLOCKED** | Direct isolated-copy `MATCH` queries for `first` and `RPG`; malformed quote probe. No Python wrapper or HTTP request. | Valid raw FTS probes returned expected document/project IDs; malformed query raised an SQLite syntax error. | Python wrappers and HTTP behavior remain untested; malformed query handling is a known concern. |
| Update project context | **NOT IMPLEMENTED** in inspected Core | Searched all application source and storage inventory; only `create_project` writes a default context file. | No update-context function, route, or command was found in `main.py` / `database.py`. | If required by V0, this is a missing capability. |
| Task operations | **NOT IMPLEMENTED** in inspected Core | Inspected all Core source files and storage inventory. | No task table, task CRUD helper, task endpoint, or task document was found. | Missing if required by V0. |
| Daily logs | **NOT IMPLEMENTED** in inspected Core | Inspected all Core source files and Markdown paths. | No daily-log function, endpoint, schema, or log file was found. | Missing if required by V0. |
| Handoffs | **NOT IMPLEMENTED** in inspected Core | Inspected all Core source files and Markdown paths. | No handoff function, endpoint, schema, or handoff file was found. | Missing if required by V0. |

## 5. Database, Index, FTS5, and Markdown consistency

### Real Core snapshot (read-only)

| Test name | Status | What was actually executed | Evidence / observed result | Issue and V0 readiness impact |
|---|---|---|---|---|
| SQLite integrity | **PASS** | Opened `index\core.db` read-only and ran `PRAGMA integrity_check`. | Result: `ok`; file size observed as 40,960 bytes. | Confirms structural integrity at audit time only. |
| Tables/schema | **PASS** | Read `sqlite_master`, `PRAGMA table_info`, `foreign_key_list`, and `index_list`. | Tables: `entries`, `projects`, FTS5 `content_search`, and FTS shadow tables. `entries` and `projects` have primary keys; no foreign keys declared. | No relational enforcement across project/entry/FTS/files. Future drift is possible. |
| Entry/FTS coverage | **PASS** | Compared all real DB entry IDs with FTS `entry_id` values. | 3 entries, 3 FTS rows; no missing or orphan IDs; FTS names align with entries. | Current state only; FTS `entry_id` is unconstrained and non-unique. |
| Project/entry alignment | **PASS** | Compared project IDs/names to entries. | Both project records have matching `project` entries and names. | Snapshot only; no FK constraint. |
| Markdown/file alignment | **PASS** | Resolved all entry locations inside Core and checked each file exists; compared storage inventory. | Three indexed Markdown locations exist; all three Markdown files are indexed. RPG Game context exists. | Current locations are safe; route code does not enforce containment for arbitrary DB locations. |
| Markdown/FTS text consistency | **PASS** | Compared each Markdown text with corresponding FTS content after normalizing CRLF to LF. | All three match after newline normalization. | Does not validate automatic reindex/update behavior after a future file edit. |
| Duplicate names in real data | **PASS** | Grouped entries/projects by display name with count > 1. | No duplicates in the current Core DB. | Schema permits duplicates, as demonstrated in the isolated copy. |

### Isolated-copy behavioral probes (not execution of Python application code)

| Test name | Status | What was actually executed | Evidence / observed result | Issue and V0 readiness impact |
|---|---|---|---|---|
| Duplicate entry display name permitted | **PASS** | In the disposable DB copy, inserted a new entry ID using existing display name `Test Document`. | Insert succeeded. | The schema does not prevent duplicates; `find_entry_by_name(...).fetchone()` can select an unspecified duplicate. This does not test the endpoint’s derived-ID 409 path. |
| Invalid identifier DB lookup | **PASS** | Queried a nonexistent ID in the isolated copy. | Returned no row (`null` from the test harness). | Source maps this to 404, but HTTP behavior remains blocked. |
| Malformed FTS expression | **FAIL** | Queried FTS `MATCH` with an unmatched quote on the isolated copy. | SQLite reported `unterminated string`. | App error handling / stable HTTP response not established. |
| SQLite persistence across reopen | **PASS** | Inserted unique project, entry, and FTS marker rows into the isolated copy; closed and reopened the connection; selected all three. | All three rows persisted after reopen. | Confirms SQLite persistence on the copied DB, not app restart/startup behavior. |
| Partial project-record failure state | **FAIL** | In the isolated copy, inserted and committed a project row only, then closed/reopened and queried its matching entry/FTS rows. | Project row persisted; corresponding entry and FTS rows were absent. | Confirms schema permits orphan project records. It simulates the first committed step, not an injected exception in the actual Python workflow. Source’s separate commits/filesystem writes make partial state plausible. |
| Real Core write protection | **PASS** | All write probes targeted the byte-for-byte copied DB under `.work`; real DB used read-only open. | Synthetic row IDs exist only in the isolated copy. | No real Core data was modified. |

## 6. Restart, initialization, transaction, error, and recovery review

| Test name | Status | What was actually executed | Evidence / observed result | Issue and V0 readiness impact |
|---|---|---|---|---|
| Restart Core process and verify persistence | **BLOCKED** | No app process could be started because Python was inaccessible. | No API process restart occurred. | App-level persistence is unverified. SQLite reopen test is not a substitute. |
| Database initialization on fresh database | **BLOCKED** | Inspected `initialize_database` and all call sites in the available source; Python function itself was not run. | Function creates three tables but is invoked only in `database.py`’s `__main__` block; visible FastAPI app startup has no initializer. That same block inserts/replaces and indexes sample data. | Fresh deployment startup sequence is unclear and unverified. Running the block is unsafe on real Core without isolation. |
| Transaction boundaries | **FAIL** | Inspected helper commits and simulated a committed project-only row in the isolated copy. | `create_project_record` commits independently; `add_entry` and `index_document` each open/commit separately; filesystem writes are outside SQLite transactions. Isolated partial-state probe confirmed schema allows this state. | A failure after one stage can leave partial/inconsistent records or files. Important readiness/integrity risk. |
| Error handling | **BLOCKED** | Inspected source; ran malformed raw FTS query only on isolated DB. | Explicit HTTP 404/409 branches exist for missing document/project duplicate; other SQLite and filesystem errors have no visible translation in the inspected functions. Malformed FTS throws at SQLite layer. | Runtime status/body and cleanup behavior remain unverified. |
| Backup and recovery support | **NOT IMPLEMENTED** | Inspected all non-generated Core/repository files and database helper source. | No backup, restore, reindex/recovery procedure, snapshot API, or backup script was found in the available repository. | Recovery capability is not evidenced. Establish a tested backup/restore process before relying on persistent project data. |
| Full reindex support | **NOT IMPLEMENTED** | Inspected `index_document`. | A helper can delete and insert one FTS row, but no batch reconciliation/reindex operation or drift recovery routine is present. | FTS repair after partial writes or manual Markdown edits is not provided by inspected code. |

## 7. Implemented capabilities versus available V0 command documentation

A repository-wide text search excluding generated/virtualenv content did **not** find a document titled or mentioning **“V0 Core API Commands”** or equivalent command specification. The exact command requirements were therefore unavailable for a definitive compliance comparison.

| Capability evidenced in inspected Core | Finding |
|---|---|
| Health/root route | Declared (`GET /`); runtime not tested. |
| Search indexed content | Declared (`GET /search/{query}`) and FTS5 works for two direct query probes; HTTP path/error behavior untested. |
| Find by exact document name | Function and route declared; exact Python/API behavior untested. |
| Read document by ID | Function and route declared; Python/API behavior untested. |
| Create project | Function and route declared; mutating workflow not executed. |
| Retrieve project record | `get_project` helper exists and is used for duplicate detection; no project-retrieval HTTP route is present. Existing project rows were observed by direct SQL. |
| Update project context | Not found. |
| Task create/read/update/list operations | Not found. |
| Daily log operations | Not found. |
| Handoff create/read/update/list operations | Not found. |
| Document/context update and automatic reindex | Not found as an application operation. |
| Backup/restore/recovery | Not found. |

Treat this table as a comparison to **available code and the known baseline**, not a complete mapping to the missing command specification. The exact missing spec should be supplied before claiming V0 command compliance.

## 8. Main issues and risks

1. **No verified runtime:** configured Python base executable cannot be accessed; Core startup and all API behavior remain unproven.
2. **Missing requested operations:** update context, tasks, daily logs, and handoffs do not appear in inspected Core code. Project retrieval exists only as a helper, not an HTTP route.
3. **No exact API command specification:** referenced V0 API Commands document is absent from available files; requirements coverage cannot be finalized.
4. **No cross-store atomicity:** project record, entry, FTS row, and Markdown file are written in separate operations. The isolated-copy partial-write probe demonstrated that the schema permits an incomplete project state.
5. **No foreign keys or FTS uniqueness:** database does not enforce project/entry/FTS linkage; duplicate display names are permitted.
6. **Unsafe-path concerns:** project name becomes a filesystem path and stored location is joined to Core without a visible resolved-path containment check. Static finding only; no traversal input was sent.
7. **Malformed FTS handling:** raw unmatched-quote expression raises SQLite error; API response/error mapping is untested and not visibly handled.
8. **Initialization/recovery gaps:** app startup has no visible initialization hook; no backup/restore or full reindex procedure was found.
9. **Dependency reproducibility:** packages exist in venv metadata, but no dependency manifest was found and no imports could run.

## 9. Prioritized blockers before V0 can be considered complete

### P0 — Establish reproducible runtime and test environment

Restore or choose an authorized Python interpreter compatible with the project and create/verify a separate environment without modifying Core data. Confirm imports and app startup, then run a repeatable test suite against a cloned database and storage tree.

### P0 — Obtain the required API command contract

Provide the V0 Core API Commands document or authoritative checklist. Map every command to a route/function and an executed test. Until then, scope completeness cannot be decided.

### P1 — Implement/verify missing required operations

If the V0 contract includes context updates, tasks, daily logs, handoffs, project retrieval, or document updates, these are not present in the inspected implementation and require a separately authorized development task.

### P1 — Prove safe and consistent writes

In an isolated integration environment, test successful project creation, duplicates/collisions, path traversal strings, filesystem permission/IO failures, and injected failures after each write stage. Define atomicity/compensation and validate no partial project/entry/FTS/file residue remains.

### P1 — Harden and test path/input and error behavior

Verify containment for creation/read paths; define name and identifier validation; return deliberate, stable API errors for malformed FTS and storage/database failures.

### P2 — Define initialization, backup, and recovery

Document safe bootstrap behavior, schema versioning, backup/restore, and full index reconciliation. Test restore and reindex against a copy before relying on persistent project data.

## 10. Final assessment

### Working (evidence-based)

- SQLite database opens read-only and passes `PRAGMA integrity_check`.
- Current records, FTS rows, project entries, and Markdown files reconcile; text matches after CRLF normalization.
- Direct FTS queries for `first` and `RPG` return the expected IDs.
- SQLite data written to an isolated copy persists across close/reopen.

### Broken or risky (evidence-based / static)

- The configured Python runtime is inaccessible, so Core cannot be started with the available environment as configured.
- Raw malformed FTS input fails at SQLite; no visible app-level handling was found.
- Schema allows duplicate display names and partial project/entry/FTS state; an isolated partial-write probe reproduced the latter.
- Creation/read paths have static containment concerns; not exploited.

### Missing in inspected implementation

- Project-context update operation.
- Task operations.
- Daily-log operations.
- Handoff operations.
- Project-retrieval HTTP route.
- Full reindex/recovery and backup/restore operations.

### Blocked or unverified

- FastAPI startup and all HTTP routes with valid/invalid inputs.
- Actual Python helper execution, project creation, API duplicate handling, missing-file HTTP behavior, unsafe-path behavior, and application restart persistence.
- Compatibility/importability of the packages present in venv metadata.
- Exact compliance against the absent V0 Core API Commands specification.

**Conclusion:** Overall readiness is **INCONCLUSIVE — not demonstrated ready**. The current database snapshot is consistent, but the runtime/API has not been functionally verified and multiple expected operational capabilities are absent from the inspected code. Do not claim Jarvis Core V0 is fully working or complete. This audit stops here; no fixes or implementation changes were made.
