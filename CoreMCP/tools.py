"""MCP tool definitions; all operations delegate to the Core HTTP API."""

from __future__ import annotations

from typing import Annotated, Literal, NotRequired, TypedDict

from pydantic import Field
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

try:
    from .core_client import CoreAPIClient, CoreClientError
except ImportError:  # Support `python server.py` launched by an MCP host.
    from core_client import CoreAPIClient, CoreClientError


class ResourceResult(TypedDict):
    id: str
    type: str
    name: str
    location: str


class ReadResult(ResourceResult):
    # Single flat shape for both read variants (Markdown: content; Folder:
    # children). A plain TypedDict keeps the MCP SDK from wrapping the
    # result in {"result": ...} the way a union return annotation does,
    # so structured_content matches the Core API response exactly.
    content: NotRequired[str]
    children: NotRequired[list[FolderTreeItem]]


class FolderTreeItem(ResourceResult, total=False):
    children: list[FolderTreeItem]


class MarkdownReadResult(ResourceResult):
    content: str


class SearchResult(TypedDict):
    id: str
    type: str
    name: str
    location: str
    parent_id: str | None
    metadata: str | None


class SearchCoreResult(TypedDict):
    query: str
    results: list[SearchResult]


class TaskResult(TypedDict):
    id: str
    project_id: str
    name: str
    description: str
    status: Literal["pending", "in_progress", "blocked", "completed"]
    created_at: str
    updated_at: str
    parent_task_id: str | None
    level: int


class DeleteResult(TypedDict):
    resource_type: Literal[
        "folder",
        "project",
        "task",
        "document",
        "handoff",
        "daily_log",
        "project_daily_log",
    ]
    resource_id: str


def build_server(core_client: CoreAPIClient) -> MCPServer:
    """Build a protocol server around the injected Core API client."""
    server = MCPServer(
        name="Jarvis Core MCP",
        version="0.1.0",
        instructions=(
            "These nine tools expose Jarvis Core V0 capabilities through its local HTTP API. "
            "Use stable resource IDs returned by Core. Task creation requires an existing project. "
            "Core validates and performs every operation; do not infer filesystem paths."
        ),
        log_level="WARNING",
    )

    async def invoke(call):
        try:
            return await call
        except CoreClientError as exc:
            raise ToolError(exc.public_message) from None

    @server.tool()
    async def create(
        resource_type: Annotated[
            Literal["folder", "document"],
            Field(description="Create a folder or a Markdown document."),
        ],
        name: Annotated[
            str,
            Field(description="Resource name; document names must end in .md."),
        ],
        parent_id: Annotated[
            str | None,
            Field(description="Optional stable ID of the parent folder; null creates at the storage root."),
        ] = None,
        content: Annotated[
            str,
            Field(description="Initial Markdown content for a document; defaults to empty."),
        ] = "",
    ) -> ResourceResult:
        """Create one folder or Markdown document through Jarvis Core."""
        return await invoke(
            core_client.create(resource_type, name, parent_id, content)
        )

    @server.tool()
    async def read(
        resource_id: Annotated[
            str,
            Field(min_length=1, description="Stable resource ID returned by Core."),
        ],
    ) -> ReadResult:
        """Read a Markdown resource or a complete recursive folder tree by stable ID."""
        return await invoke(core_client.read(resource_id))

    @server.tool()
    async def edit(
        resource_id: Annotated[
            str,
            Field(min_length=1, description="Stable ID of an indexed Markdown resource."),
        ],
        content: Annotated[str, Field(description="Markdown text to replace or append.")],
        mode: Annotated[
            Literal["replace", "append"],
            Field(description="Replace the content, or append text using Core's append behavior."),
        ] = "replace",
    ) -> MarkdownReadResult:
        """Replace or append Markdown content while preserving the resource ID."""
        return await invoke(core_client.edit(resource_id, content, mode))

    @server.tool()
    async def rename(
        resource_id: Annotated[
            str,
            Field(min_length=1, description="Stable ID of a folder or document."),
        ],
        name: Annotated[str, Field(description="New folder or Markdown document name.")],
    ) -> ResourceResult:
        """Rename a folder or document by stable ID; descendant IDs remain stable."""
        return await invoke(core_client.rename(resource_id, name))

    @server.tool()
    async def move(
        resource_id: Annotated[
            str,
            Field(min_length=1, description="Stable ID of a folder or document."),
        ],
        parent_id: Annotated[
            str | None,
            Field(description="Destination parent folder ID; null moves the resource to the storage root."),
        ] = None,
    ) -> ResourceResult:
        """Move a folder or document by stable ID without changing its identity."""
        return await invoke(core_client.move(resource_id, parent_id))

    @server.tool()
    async def delete(
        resource_id: Annotated[
            str,
            Field(min_length=1, description="Stable ID of exactly one resource to delete."),
        ],
    ) -> DeleteResult:
        """Delete one resource by ID; Core applies its supported recursive behavior and root protection."""
        return await invoke(core_client.delete(resource_id))

    @server.tool()
    async def search_core(
        query: Annotated[str, Field(description="Search text or expression accepted by Core.")],
    ) -> SearchCoreResult:
        """Search Jarvis Core's existing FTS index and return matching resource descriptors."""
        return await invoke(core_client.search_core(query))

    @server.tool()
    async def create_task(
        project_id: Annotated[
            str,
            Field(min_length=1, description="ID of a project that already exists in Core."),
        ],
        name: Annotated[
            str,
            Field(min_length=1, max_length=200, description="Nonblank task name (at most 200 characters)."),
        ],
        description: Annotated[
            str,
            Field(max_length=10000, description="Optional task description; at most 10,000 characters."),
        ] = "",
        parent_task_id: Annotated[
            str | None,
            Field(min_length=1, description="Optional parent task ID in the same project."),
        ] = None,
    ) -> TaskResult:
        """Create a task under an existing project, optionally under a task in that project."""
        return await invoke(
            core_client.create_task(project_id, name, description, parent_task_id)
        )

    @server.tool()
    async def update_task_status(
        task_id: Annotated[str, Field(min_length=1, description="Stable task ID.")],
        status: Annotated[
            Literal["pending", "in_progress", "blocked", "completed"],
            Field(description="New task status accepted by Core."),
        ],
    ) -> TaskResult:
        """Set a task's status to one of Core's four supported values."""
        return await invoke(core_client.update_task_status(task_id, status))

    return server
