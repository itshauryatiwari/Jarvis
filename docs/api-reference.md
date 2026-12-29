# API reference

This page lists every public Core HTTP route and every MCP tool in CoreMCP. It is based on `Core/main.py` and `CoreMCP/tools.py` as implemented in V0.

## Conventions

- Successful responses use HTTP 200, including creates.
- Request fields are JSON unless a value sits in the path.
- Request models reject unknown fields (`extra="forbid"`). Validation failures return HTTP 400 with `{"detail": "Invalid request parameters"}`.
- Error responses use `{"detail": "..."}`. Common statuses are 400 (invalid input), 403 (forbidden path or inaccessible storage), 404 (not found), 409 (conflict), and 500 (internal failure or recovery required).
- Resources are addressed by stable IDs returned by Core, never by filesystem paths.
- IDs stay the same across edit, rename, and move.

## Public Core routes

Core exposes eleven public routes. Nine of them are the semantic commands. Two are supporting routes.

| Route | Purpose | In MCP? |
| --- | --- | --- |
| `GET /` | Health check. Returns `{"status": "Jarvis Core is running"}`. | No |
| `POST /resources` | Command `create`. | Yes — `create` |
| `GET /resources/{resource_id}` | Command `read`. | Yes — `read` |
| `PUT /resources/{resource_id}` | Command `edit`. | Yes — `edit` |
| `PATCH /resources/{resource_id}/name` | Command `rename`. | Yes — `rename` |
| `PATCH /resources/{resource_id}/location` | Command `move`. | Yes — `move` |
| `DELETE /resources/{resource_id}` | Command `delete`. | Yes — `delete` |
| `GET /search/{query}` | Command `search_core`. | Yes — `search_core` |
| `POST /projects/{project_id}/tasks` | Command `create_task`. | Yes — `create_task` |
| `PUT /tasks/{task_id}/status` | Command `update_task_status`. | Yes — `update_task_status` |
| `GET /projects/{project_id}/tasks` | List a project's tasks. Supporting route, not a tenth command. | No |

`DELETE /resources` (without an ID) is deliberately hidden from the OpenAPI schema and returns 404. Deletion works only through the stable-ID path route.

## Command details

### create — `POST /resources`

Request JSON:

| Field | Type | Required | Notes |
| --- | --- | --- | --- |
| `resource_type` | `"folder"` or `"document"` | Yes | Only these two values. Projects and tasks are not created here. |
| `name` | string | Yes | Path-safe. Document names must end in `.md`. Folder names must not end in `.md`. Windows reserved names are rejected. |
| `parent_id` | string or null | No | Parent folder ID. Null or omitted creates at the storage root (`storage/folders/` or `storage/markdown/`). |
| `content` | string | No, default `""` | Initial Markdown for documents. Non-empty content on a folder is rejected with 400. |

Response 200: `{id, type, name, location}`.

Errors: 400 invalid name or folder content; 404 parent folder not found; 409 name already exists at that location.

### read — `GET /resources/{resource_id}`

No body. The ID selects the resource type.

Markdown response 200: `{id, type, name, location, content}`. This covers documents, projects (their `context.md`), handoffs, and daily logs, because all of them are indexed Markdown.

Folder response 200: `{id, type, name, location, children}`. `children` is recursive. Folder children carry their own `children`. Markdown children carry only `{id, type, name, location}`; read their content with a separate `read` call by ID.

Errors: 404 resource not found, or indexed but missing from storage; 403 forbidden path or inaccessible file.

### edit — `PUT /resources/{resource_id}`

Request JSON: `content` (required string) and `mode` (`"replace"` default, or `"append"`).

Supported types are indexed Markdown: `document`, `project`, `daily_log`, `project_daily_log`, `handoff`. Folders cannot be edited.

Response 200: `{id, type, name, location, content}` with the full new content. In append mode, Core inserts a newline separator if the existing content does not end with one.

Errors: 400 content is not text; 403 storage inaccessible; 404 Markdown resource or file not found; 500 write failure.

### rename — `PATCH /resources/{resource_id}/name`

Request JSON: `{name}`. Supports folders and documents only. The filesystem entry moves, indexed descendant locations update, and all IDs stay the same.

Response 200: `{id, type, name, location}` with the new name and location.

Errors: 400 invalid name; 404 resource not found; 409 destination name already exists.

### move — `PATCH /resources/{resource_id}/location`

Request JSON: `{parent_id}`. Null or omitted moves the resource to the storage root. Supports folders and documents only. Moving a folder into itself or one of its descendants is rejected.

Response 200: `{id, type, name, location}` with the new location.

Errors: 400 invalid target; 404 resource or parent folder not found; 409 destination name already exists or invalid descendant move.

### delete — `DELETE /resources/{resource_id}`

No body. One resource per request. Core looks up the ID type from the index, with a fallback check of the `tasks` table.

Response 200: `{resource_type, resource_id}`. `resource_type` is one of `folder`, `project`, `task`, `document`, `handoff`, `daily_log`, `project_daily_log`.

Deletion behavior by type:

- **Folder:** recursive. Refuses when the folder holds unindexed files or an indexed descendant points outside the folder.
- **Project:** recursive. Deletes the project record, its tasks, its indexed entries, and its storage directory. Global daily logs are preserved.
- **Task:** deletes the task and its owned descendants in child-first order.
- **Document, handoff, daily logs:** deletes the single indexed entry and its file.

Errors: 400 empty ID; 403 storage inaccessible; 404 not found; 409 relationship conflict, including the protected storage root; 500 deletion failure or recovery required.

### search_core — `GET /search/{query}`

The query is an FTS5 expression in the path. CoreMCP URL-quotes it before sending.

Response 200: `{query, results}`. Each result is `{id, type, name, location, parent_id, metadata}`. `parent_id` and `metadata` can be null. Results match names and Markdown content in the FTS5 index.

Errors: 400 `Invalid search query syntax` when the FTS5 expression is malformed.

### create_task — `POST /projects/{project_id}/tasks`

Path: `project_id` must name an existing project record.

Request JSON:

| Field | Type | Required | Notes |
| --- | --- | --- | --- |
| `name` | string | Yes | Nonblank, max 200 characters. |
| `description` | string | No, default `""` | Max 10,000 characters. |
| `parent_task_id` | string or null | No | Parent task in the same project. Blank strings are rejected. |

Response 200: `{id, project_id, name, description, status, created_at, updated_at, parent_task_id, level}`. New tasks start with status `pending`. `level` is the depth in the task hierarchy (0 for top-level), computed from parents at read time.

Errors: 400 blank name or parent task in another project; 404 project not found or parent task not found; 409 generated ID collision.

### update_task_status — `PUT /tasks/{task_id}/status`

Request JSON: `{status}` with one of `pending`, `in_progress`, `blocked`, `completed`.

Response 200: the full task record, same shape as `create_task`.

Errors: 400 blank task ID; 404 task not found.

### List project tasks — `GET /projects/{project_id}/tasks`

Returns an array of task records in the same shape, ordered by `created_at`, then ID. Returns 404 when the project does not exist, and 500 if the stored hierarchy contains a cycle or a dangling parent. This route is not exposed as an MCP tool.

## MCP tool mapping

CoreMCP exposes exactly the nine commands. Each tool forwards one fixed Core route with the same field names. CoreMCP adds no storage access and no business logic.

| MCP tool | Core API call | Arguments | Result |
| --- | --- | --- | --- |
| `create` | `POST /resources` | `resource_type`, `name`, optional `parent_id`, optional `content` | `{id, type, name, location}` |
| `read` | `GET /resources/{resource_id}` | `resource_id` | Markdown `{id, type, name, location, content}` or folder `{id, type, name, location, children}` |
| `edit` | `PUT /resources/{resource_id}` | `resource_id`, `content`, optional `mode` | `{id, type, name, location, content}` |
| `rename` | `PATCH /resources/{resource_id}/name` | `resource_id`, `name` | `{id, type, name, location}` |
| `move` | `PATCH /resources/{resource_id}/location` | `resource_id`, optional `parent_id` | `{id, type, name, location}` |
| `delete` | `DELETE /resources/{resource_id}` | `resource_id` | `{resource_type, resource_id}` |
| `search_core` | `GET /search/{query}` | `query` | `{query, results}` |
| `create_task` | `POST /projects/{project_id}/tasks` | `project_id`, `name`, optional `description`, optional `parent_task_id` | Full task record |
| `update_task_status` | `PUT /tasks/{task_id}/status` | `task_id`, `status` | Full task record |

`structured_content` for each tool matches the Core response body field for field. For `read`, both variants are represented by one flat result type: `id`, `type`, `name`, and `location` are always present; `content` appears for Markdown and `children` appears for folders.

Invalid MCP arguments are rejected by the MCP input schema before any Core call. Core errors come back as MCP tool errors (`is_error=true`) carrying the HTTP status and a safe detail message. Details from 5xx responses are generalized, except messages starting with `Recovery required:`. Absolute paths in forwarded details are replaced with `[path omitted]`. Connection failures and timeouts return actionable text naming the environment variables to check.

## Internal implementation details (not public API)

The following exist in `Core/main.py` and `Core/index/database.py` for Core internals, existing data, and tests. They have no HTTP route and no MCP tool:

- Project creation (`create_project`), project context read/update, project logging toggle.
- Daily-log append and handoff save.
- Find-by-name document lookup.
- Resource staging helpers used during deletion.

Because these are not routes, MCP hosts cannot call them. The `Core/README.md` command table describes the same public surface.
