# Release checklist

Final verification list for the Jarvis Core V0 release. Items are grouped by who owns them. Check an item only when its evidence exists; do not carry forward unchecked boxes as implicit passes.

## Completed before this documentation

- [x] Core implements the nine semantic commands over HTTP with HTTP 200 success responses.
- [x] CoreMCP exposes exactly the same nine commands as MCP tools over STDIO.
- [x] CoreMCP forwards fixed routes only and never accesses `CoreStorage/` directly.
- [x] Core and CoreMCP test suites were run and verified by the project owner.
- [x] A Core–MCP integration test was run successfully by the project owner.
- [x] The MCP `read` response returns flat `structured_content` matching Core (Markdown `content`, folder `children`) with no `result` wrapper.
- [x] Existing documentation retained: `Core/README.md`, `CoreMCP/README.md`, and `Jarvis_Master_System_Specification.md`.
- [x] This `docs/` set and the root `README.md` describe the implemented code, including known limitations.

## User-side verification (run before release)

Run these on the release machine. Record the output; fix failures before tagging the release.

**Installation**

- [ ] Fresh Core environment installs from `Core/requirements.txt` on CPython 3.14.6 (64-bit).
- [ ] Fresh CoreMCP environment installs from `CoreMCP/requirements.txt` on CPython 3.14.6 (64-bit).
- [ ] `CoreStorage/` layout matches [Architecture](architecture.md#corestorage): `index/core.db`, `storage/`, `backups/`.

**Configuration**

- [ ] Core starts with no environment variables set.
- [ ] CoreMCP rejects a non-loopback `JARVIS_CORE_API_BASE_URL` at startup.
- [ ] `JARVIS_CORE_API_TIMEOUT_SECONDS` accepts positive numbers and rejects invalid values.

**Testing**

- [ ] Core tests pass: `.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" -v` from `Core/`.
- [ ] CoreMCP tests pass: `.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_mcp_protocol.py" -v` from `CoreMCP/`.
- [ ] STDIO subprocess test passes (`-k "stdio_subprocess"`).
- [ ] No test run touches real `CoreStorage/` data (tests use temporary directories and a mock API).

**API verification**

- [ ] `GET /` returns `{"status": "Jarvis Core is running"}`.
- [ ] All nine command routes respond per [API reference](api-reference.md#public-core-routes).
- [ ] Validation errors return HTTP 400 `Invalid request parameters`.
- [ ] `GET /projects/{project_id}/tasks` lists tasks and 404s for unknown projects.
- [ ] Retired `DELETE /resources` returns 404 and is absent from OpenAPI.

**MCP verification**

- [ ] Tool discovery lists exactly nine tools with input and output schemas.
- [ ] Each tool forwards the exact route and payload in [API reference](api-reference.md#mcp-tool-mapping).
- [ ] `read` returns flat `structured_content` for both folders and Markdown documents.
- [ ] Core errors surface as MCP tool errors with HTTP status; `Recovery required:` marker is preserved.
- [ ] Core stopped produces an actionable unavailable message, not a crash or partial success.

**Documentation verification**

- [ ] Every internal link in `README.md` and `docs/` resolves to an existing file and heading.
- [ ] Every command and path in the docs matches the repository layout.
- [ ] Root `README.md` links all five docs and both component READMEs.

## Deferred (not part of V0)

- Public project creation, project-context, logging, daily-log, and handoff commands over HTTP/MCP.
- Automated backup, restore, and startup reconciliation.
- Authentication, authorization, and confirmation policy.
- Any Mind/Vera/model behavior.

See [Limitations and safety](limitations-and-safety.md#deferred-capabilities) before planning post-V0 work.

## Release decision

- [ ] Owner confirms user-side verification above is complete.
- [ ] Known discrepancies (if any) are recorded in the release notes, not silently fixed in code.
- [ ] Tag or snapshot the repository state that passed verification.

Phase 8 documentation is ready for final user acceptance once the user-side items above pass on the release machine. Documentation authorship does not claim those runs.
