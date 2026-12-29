from pathlib import Path
import tempfile
import os
import shutil
import threading
from datetime import datetime
from uuid import uuid4
from typing import Literal

from contextlib import asynccontextmanager
import sqlite3

from fastapi import FastAPI, HTTPException
from fastapi.openapi.utils import get_openapi
from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from storage_config import (
    CORE_STORAGE_ROOT,
    LOCAL_TIMEZONE,
    initialize_storage_directories,
)

from index.database import (
    AmbiguousEntryNameError,
    InvalidSearchQuery,
    RecoveryRequiredError,
    get_entry,
    get_children,
    get_connection,
    search_index,
    find_entry_by_name,
    create_project_bundle,
    get_project,
    initialize_database,
    TaskIdConflictError,
    TaskProjectNotFoundError,
    TaskParentNotFoundError,
    TaskParentProjectMismatchError,
    update_indexed_document_with_markdown,
    append_indexed_log,
    create_handoff_record,
    set_project_logging_enabled,
    ProjectLoggingDisabledError,
    create_task_record,
    get_tasks_for_project,
    update_task_status_record,
    delete_resource_records,
    create_resource_record,
    rename_or_move_resource_record,
    ResourceNotFoundError,
    ResourceTypeMismatchError,
    ResourceRelationshipError,
)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    initialize_storage_directories(CORE_STORAGE_ROOT)
    initialize_database()
    yield

class ProjectContextUpdate(BaseModel):
    content: str


class LogAppendRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entry: str
    project_id: str | None = None


class ProjectLoggingUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: StrictBool


class HandoffSaveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str
    content: str


class TaskCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(max_length=200)
    description: str = Field(default="", max_length=10000)
    parent_task_id: str | None = Field(default=None, min_length=1)

    @field_validator("parent_task_id")
    @classmethod
    def parent_id_must_not_be_blank(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("Parent task ID cannot be empty")
        return value

    @field_validator("name")
    @classmethod
    def name_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Task name cannot be empty")
        return value


class TaskStatusUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["pending", "in_progress", "blocked", "completed"]


class SearchResultResponse(BaseModel):
    id: str
    type: str
    name: str
    location: str
    parent_id: str | None
    metadata: str | None


class SearchCoreResponse(BaseModel):
    query: str
    results: list[SearchResultResponse]


class ReadDocumentResponse(BaseModel):
    id: str
    type: str
    name: str
    location: str
    content: str


class ProjectContextResponse(BaseModel):
    id: str
    type: Literal["project"]
    name: str
    location: str
    content: str


class CreateProjectResponse(BaseModel):
    id: str
    type: Literal["project"]
    name: str
    location: str


class TaskResponse(BaseModel):
    id: str
    project_id: str
    name: str
    description: str
    status: Literal["pending", "in_progress", "blocked", "completed"]
    created_at: str
    updated_at: str
    parent_task_id: str | None
    level: int


class LogAppendResponse(BaseModel):
    id: str
    type: Literal["daily_log", "project_daily_log"]
    name: str
    location: str
    timestamp: str
    content: str


class DeleteResourceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resource_type: Literal[
        "project",
        "task",
        "document",
        "handoff",
        "daily_log",
        "project_daily_log",
    ]
    resource_id: str = Field(min_length=1)

    @field_validator("resource_id")
    @classmethod
    def resource_id_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Resource ID cannot be empty")
        return value


class DeleteResourceResponse(BaseModel):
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


class ErrorResponse(BaseModel):
    detail: str


class HandoffResponse(BaseModel):
    id: str
    type: Literal["handoff"]
    name: str
    location: str


class CreateResourceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resource_type: Literal["folder", "document"]
    name: str
    parent_id: str | None = None
    content: str = ""


class EditResourceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: str
    mode: Literal["replace", "append"] = "replace"


class RenameResourceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str


class MoveResourceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    parent_id: str | None = None


class ResourceResponse(BaseModel):
    id: str
    type: str
    name: str
    location: str


class MarkdownReadResponse(ResourceResponse):
    content: str


class FolderTreeItemResponse(ResourceResponse):
    children: list["FolderTreeItemResponse"] | None = None


class FolderReadResponse(ResourceResponse):
    children: list[FolderTreeItemResponse]


class DeleteCommandRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resource_id: str = Field(min_length=1)

    @field_validator("resource_id")
    @classmethod
    def resource_id_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Resource ID cannot be empty")
        return value


app = FastAPI(title="Jarvis Core", lifespan=lifespan)

CORE_ROOT = Path(__file__).parent
_daily_log_locks_guard = threading.Lock()
_daily_log_locks: dict[str, threading.Lock] = {}


def _daily_log_lock(path: Path) -> threading.Lock:
    lock_key = str(path.resolve())
    with _daily_log_locks_guard:
        return _daily_log_locks.setdefault(lock_key, threading.Lock())


def set_project_logging(project_id: str, enabled: bool):
    if not isinstance(project_id, str) or not project_id.strip():
        raise HTTPException(status_code=400, detail="Project ID cannot be empty")
    if not isinstance(enabled, bool):
        raise HTTPException(status_code=400, detail="Enabled must be a boolean")

    result = set_project_logging_enabled(project_id, enabled)
    if result is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return {"project_id": project_id, "logging_enabled": result}


def append_log(entry: str, project_id: str | None = None):
    if not isinstance(entry, str) or not entry.strip():
        raise HTTPException(status_code=400, detail="Log entry cannot be empty")
    if project_id is not None and (
        not isinstance(project_id, str) or not project_id.strip()
    ):
        raise HTTPException(status_code=400, detail="Project ID cannot be empty")

    current_time = datetime.now(LOCAL_TIMEZONE)
    timestamp = current_time.isoformat(timespec="seconds")
    log_date = current_time.date().isoformat()
    if project_id is None:
        entry_id = f"daily_log_{log_date.replace('-', '_')}"
        entry_type = "daily_log"
        name = f"Daily Jarvis Log {log_date}"
        log_path = CORE_STORAGE_ROOT / "storage" / "markdown" / f"daily-log-{log_date}.md"
    else:
        project_entry = get_entry(project_id)
        if project_entry is None or project_entry[1] != "project":
            raise HTTPException(status_code=404, detail="Project not found")
        project_context_path = _resolve_document_path(project_entry[3])
        log_path = project_context_path.parent / "logs" / f"daily-log-{log_date}.md"
        entry_id = f"project_daily_log_{project_id}_{log_date.replace('-', '_')}"
        entry_type = "project_daily_log"
        name = f"Project Daily Log {project_id} {log_date}"

    if log_path.is_symlink():
        raise HTTPException(status_code=403, detail="Daily log path is forbidden")

    try:
        relative_location = log_path.relative_to(CORE_STORAGE_ROOT)
        resolved_log_path = _resolve_document_path(
            str(relative_location).replace("\\", "/")
        )
    except (ValueError, OSError, RuntimeError):
        raise HTTPException(status_code=403, detail="Daily log path is forbidden") from None

    location = str(relative_location).replace("\\", "/")
    checkpoint = {"attempted": False, "existed": False, "size": 0}
    block = f"### {timestamp}\n\n{entry}"
    if not entry.endswith("\n"):
        block += "\n"
    block += "\n---\n\n"
    encoded_block = block.encode("utf-8")

    def append_markdown() -> str:
        resolved_log_path.parent.mkdir(parents=True, exist_ok=True)
        checkpoint["existed"] = resolved_log_path.exists()
        if checkpoint["existed"]:
            if not resolved_log_path.is_file():
                raise IsADirectoryError(str(resolved_log_path))
            checkpoint["size"] = resolved_log_path.stat().st_size

        with resolved_log_path.open("ab") as stream:
            checkpoint["attempted"] = True
            if checkpoint["size"] and resolved_log_path.read_bytes()[-1:] != b"\n":
                stream.write(b"\n")
            stream.write(encoded_block)
            stream.flush()
            os.fsync(stream.fileno())
        return resolved_log_path.read_text(encoding="utf-8")

    lock = _daily_log_lock(resolved_log_path)
    with lock:
        try:
            content = append_indexed_log(
                entry_id=entry_id,
                entry_type=entry_type,
                name=name,
                location=location,
                project_id=project_id,
                append_markdown=append_markdown,
            )
        except ProjectLoggingDisabledError:
            raise HTTPException(
                status_code=409,
                detail="Project logging is disabled",
            ) from None
        except LookupError:
            raise HTTPException(status_code=404, detail="Project not found") from None
        except Exception as operation_error:
            if isinstance(operation_error, RecoveryRequiredError):
                raise
            if checkpoint["attempted"]:
                try:
                    if checkpoint["existed"]:
                        with resolved_log_path.open("r+b") as stream:
                            stream.truncate(checkpoint["size"])
                            stream.flush()
                            os.fsync(stream.fileno())
                    else:
                        resolved_log_path.unlink(missing_ok=True)
                except Exception as rollback_error:
                    raise RecoveryRequiredError(
                        "Daily log operation failed and Markdown rollback failed; "
                        "recovery is required"
                    ) from rollback_error
            if isinstance(operation_error, HTTPException):
                raise
            if isinstance(operation_error, PermissionError):
                raise HTTPException(
                    status_code=403,
                    detail="Daily log storage is not accessible",
                ) from None
            if isinstance(operation_error, OSError):
                raise HTTPException(
                    status_code=500,
                    detail="Daily log could not be written",
                ) from None
            raise

    return {
        "id": entry_id,
        "type": entry_type,
        "name": name,
        "location": location,
        "timestamp": timestamp,
        "content": content,
    }


def save_handoff(title: str, content: str):
    if not isinstance(title, str) or not title.strip():
        raise HTTPException(status_code=400, detail="Handoff title cannot be empty")
    if not isinstance(content, str) or not content.strip():
        raise HTTPException(status_code=400, detail="Handoff content cannot be empty")

    handoff_uuid = uuid4()
    handoff_id = f"handoff_{handoff_uuid}"
    name = f"Handoff: {title} [{handoff_uuid}]"
    location = f"storage/markdown/handoff-{handoff_uuid}.md"
    handoff_path = _resolve_document_path(location)
    markdown = f"# {title}\n\n{content}"
    file_created = False

    try:
        handoff_path.parent.mkdir(parents=True, exist_ok=True)
        with handoff_path.open("x", encoding="utf-8", newline="") as stream:
            file_created = True
            stream.write(markdown)
            stream.flush()
            os.fsync(stream.fileno())
        create_handoff_record(
            handoff_id=handoff_id,
            name=name,
            location=location,
            content=markdown,
        )
    except Exception as operation_error:
        if isinstance(operation_error, RecoveryRequiredError):
            raise
        if file_created:
            try:
                handoff_path.unlink()
            except Exception as rollback_error:
                raise RecoveryRequiredError(
                    "Handoff save failed and its Markdown file could not be removed; "
                    "a possible orphaned handoff requires recovery"
                ) from rollback_error
        if isinstance(operation_error, PermissionError):
            raise HTTPException(
                status_code=403,
                detail="Handoff storage is not accessible",
            ) from None
        if isinstance(operation_error, OSError):
            raise HTTPException(
                status_code=500,
                detail="Handoff could not be saved",
            ) from None
        raise

    return {
        "id": handoff_id,
        "type": "handoff",
        "name": name,
        "location": location,
    }

def _atomic_write_text(file_path: Path, content: str) -> None:
    """Write text through a unique temporary file in the same directory."""
    temporary_path = None

    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="",
            dir=file_path.parent,
            prefix=f".{file_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
            temporary_file.write(content)
            temporary_file.flush()

        # Same-directory replacement is atomic on supported local filesystems.
        temporary_path.replace(file_path)
        temporary_path = None

    finally:
        if temporary_path is not None:
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError:
                # Preserve the original error if cleanup also fails.
                pass


@app.exception_handler(RequestValidationError)
async def request_validation_error_handler(_request, _exc):
    return JSONResponse(
        status_code=400,
        content={"detail": "Invalid request parameters"},
    )


@app.exception_handler(RecoveryRequiredError)
async def recovery_required_error_handler(_request, exc):
    detail = str(exc)
    if not detail.startswith("Recovery required:"):
        detail = f"Recovery required: {detail}"
    return JSONResponse(status_code=500, content={"detail": detail})


def find_document(name: str):
    return find_entry_by_name(name)


def search_core(query: str):
    return search_index(query)


def _validated_project_id(name: str) -> str:
    if not isinstance(name, str) or not name.strip():
        raise HTTPException(status_code=400, detail="Project name cannot be empty")

    if len(name) > 100:
        raise HTTPException(
            status_code=400,
            detail="Project name must be 100 characters or fewer",
        )

    if name != name.strip() or name.endswith(".") or ".." in name:
        raise HTTPException(
            status_code=400,
            detail="Project name cannot have boundary whitespace or traversal dots",
        )

    if any(
        not character.isprintable() or character in '<>:"/\\|?*'
        for character in name
    ):
        raise HTTPException(
            status_code=400,
            detail="Project name contains a path separator or invalid filesystem character",
        )

    if not any(character.isalnum() for character in name):
        raise HTTPException(
            status_code=400,
            detail="Project name must contain at least one letter or number",
        )

    reserved_names = {
        "CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$",
        "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9",
        "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9",
        "COM¹", "COM²", "COM³", "LPT¹", "LPT²", "LPT³",
    }
    reserved_basename = name.split(".", 1)[0].rstrip(" .").upper()
    if reserved_basename in reserved_names:
        raise HTTPException(
            status_code=400,
            detail="Project name is reserved by Windows",
        )

    slug_characters = []
    pending_separator = False
    for character in name.lower():
        if character.isalnum():
            if pending_separator and slug_characters and slug_characters[-1] not in "_-":
                slug_characters.append("_")
            slug_characters.append(character)
            pending_separator = False
        elif character in "_-":
            if slug_characters and not pending_separator:
                slug_characters.append(character)
            pending_separator = True
        else:
            pending_separator = True

    slug = "".join(slug_characters).strip("_-")
    if (
        not slug
        or not slug[0].isalnum()
        or not slug[-1].isalnum()
        or any(not (character.isalnum() or character in "_-") for character in slug)
    ):
        raise HTTPException(
            status_code=400,
            detail="Project name does not produce a valid project ID",
        )

    return "project_" + slug


def read_document(document_id: str):
    result = get_entry(document_id)

    if result is None:
        raise HTTPException(
            status_code=404,
            detail="Document not found in Core Index"
        )

    entry_id, entry_type, entry_name, location, parent_id, metadata = result

    file_path = _resolve_document_path(location)

    try:
        if not file_path.is_file():
            raise HTTPException(
                status_code=404,
                detail="Document exists in Index but could not be found in storage"
            )
        content = file_path.read_text(encoding="utf-8", newline="")
    except PermissionError:
        raise HTTPException(
            status_code=403,
            detail="Access to this document is forbidden",
        ) from None
    except (FileNotFoundError, IsADirectoryError, NotADirectoryError):
        raise HTTPException(
            status_code=404,
            detail="Document exists in Index but could not be found in storage"
        ) from None

    return {
        "id": entry_id,
        "type": entry_type,
        "name": entry_name,
        "location": location,
        "content": content
    }


def read_project(project_id: str):
    result = get_entry(project_id)
    if result is None or result[1] != "project":
        raise HTTPException(
            status_code=404,
            detail="Project not found in Core Index",
        )

    return read_document(project_id)


def update_project_context(project_id: str, content: str):
    if not isinstance(content, str) or not content.strip():
        raise HTTPException(
            status_code=400,
            detail="Project context content cannot be empty",
        )

    result = get_entry(project_id)

    if result is None or result[1] != "project":
        raise HTTPException(
            status_code=404,
            detail="Project not found in Core Index",
        )

    entry_id, entry_type, entry_name, location, parent_id, metadata = result
    file_path = _resolve_document_path(location)
    write_state = {"old_content": None, "written": False}

    def write_markdown():
        try:
            if not file_path.is_file():
                raise HTTPException(
                    status_code=404,
                    detail="Project context file could not be found in storage",
                )
            old_content = file_path.read_text(encoding="utf-8")
        except PermissionError:
            raise HTTPException(
                status_code=403,
                detail="Access to this project context is forbidden",
            ) from None
        except (FileNotFoundError, IsADirectoryError, NotADirectoryError):
            raise HTTPException(
                status_code=404,
                detail="Project context file could not be found in storage",
            ) from None

        write_state["old_content"] = old_content
        try:
            _atomic_write_text(file_path, content)
        except PermissionError:
            raise HTTPException(
                status_code=403,
                detail="Access to this project context is forbidden",
            ) from None
        except OSError:
            raise HTTPException(
                status_code=500,
                detail="Project context could not be written to storage",
            ) from None

        write_state["written"] = True
        return old_content

    try:
        update_indexed_document_with_markdown(
            entry_id,
            entry_name,
            content,
            write_markdown,
        )
    except RecoveryRequiredError:
        raise
    except Exception as operation_error:
        if write_state["written"]:
            try:
                _atomic_write_text(file_path, write_state["old_content"])
            except Exception as rollback_error:
                raise RecoveryRequiredError(
                    "Index update failed and Markdown rollback also failed. "
                    "The project context file and search index may be inconsistent."
                ) from rollback_error
        raise operation_error

    return {
        "id": entry_id,
        "type": entry_type,
        "name": entry_name,
        "location": location,
        "content": content,
    }

def _resolve_document_path(location: str) -> Path:
    forbidden_detail = "Access to this document path is forbidden"
    if not isinstance(location, str) or not location:
        raise HTTPException(status_code=403, detail=forbidden_detail)

    path_parts = location.replace("\\", "/").split("/")
    if ".." in path_parts:
        raise HTTPException(status_code=403, detail=forbidden_detail)

    try:
        core_root = CORE_STORAGE_ROOT.resolve()
        stored_path = Path(location)
        if not stored_path.is_absolute() and (stored_path.drive or stored_path.root):
            raise HTTPException(status_code=403, detail=forbidden_detail)

        candidate = stored_path if stored_path.is_absolute() else core_root / stored_path
        resolved_path = candidate.resolve()
    except HTTPException:
        raise
    except (OSError, RuntimeError, ValueError):
        raise HTTPException(status_code=403, detail=forbidden_detail) from None

    if not resolved_path.is_relative_to(core_root):
        raise HTTPException(status_code=403, detail=forbidden_detail)

    return resolved_path


def _resolve_deletion_path(location: str) -> Path:
    """Resolve an indexed path for deletion without following parent symlinks."""
    _resolve_document_path(location)
    candidate = _lexical_resource_path(location)
    root = Path(os.path.abspath(CORE_STORAGE_ROOT))
    relative_path = candidate.relative_to(root)
    current = root
    for component in relative_path.parts[:-1]:
        current = current / component
        is_junction = getattr(current, "is_junction", None)
        if current.is_symlink() or (is_junction is not None and is_junction()):
            raise HTTPException(
                status_code=403,
                detail="Access to this resource path is forbidden",
            )
    return candidate


def _lexical_resource_path(location: str) -> Path:
    """Return the normalized stored path without following its final symlink."""
    stored_path = Path(location)
    root = Path(os.path.abspath(CORE_STORAGE_ROOT))
    candidate = stored_path if stored_path.is_absolute() else root / stored_path
    candidate = Path(os.path.abspath(candidate))

    try:
        relative_path = candidate.relative_to(root)
    except ValueError:
        raise HTTPException(
            status_code=403,
            detail="Access to this resource path is forbidden",
        ) from None

    return candidate


def _validate_resource_name(name: str, resource_type: str) -> str:
    if not isinstance(name, str) or not name.strip():
        raise HTTPException(status_code=400, detail="Resource name cannot be empty")
    if (
        name != name.strip()
        or name in {".", ".."}
        or name.endswith((".", " "))
        or any(character in '<>:"/\\|?*' or not character.isprintable() for character in name)
    ):
        raise HTTPException(status_code=400, detail="Resource name is invalid")
    reserved_names = {
        "CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$",
        *(f"COM{number}" for number in range(1, 10)),
        *(f"LPT{number}" for number in range(1, 10)),
        "COM¹", "COM²", "COM³", "LPT¹", "LPT²", "LPT³",
    }
    if name.split(".", 1)[0].upper() in reserved_names:
        raise HTTPException(status_code=400, detail="Resource name is reserved by Windows")
    if resource_type == "document" and Path(name).suffix.lower() != ".md":
        raise HTTPException(status_code=400, detail="Markdown file names must end in .md")
    if resource_type == "folder" and Path(name).suffix.lower() == ".md":
        raise HTTPException(status_code=400, detail="Folder names cannot end in .md")
    return name


def _resource_root_location(resource_type: str) -> Path:
    directory = "folders" if resource_type == "folder" else "markdown"
    return CORE_STORAGE_ROOT / "storage" / directory


def _resource_location(name: str, resource_type: str, parent_id: str | None) -> str:
    if parent_id is None:
        candidate = _resource_root_location(resource_type) / name
    else:
        parent = get_entry(parent_id)
        if parent is None or parent[1] != "folder":
            raise HTTPException(status_code=404, detail="Parent folder not found")
        parent_path = _resolve_document_path(parent[3])
        if not parent_path.is_dir():
            raise HTTPException(status_code=404, detail="Parent folder not found in storage")
        candidate = parent_path / name
    try:
        relative = candidate.relative_to(CORE_STORAGE_ROOT)
        _resolve_document_path(str(relative).replace("\\", "/"))
    except (ValueError, OSError, RuntimeError):
        raise HTTPException(status_code=403, detail="Resource path is forbidden") from None
    return str(relative).replace("\\", "/")


def create_resource(request: CreateResourceRequest):
    resource_type = request.resource_type
    name = _validate_resource_name(request.name, resource_type)
    if resource_type == "folder" and request.content:
        raise HTTPException(status_code=400, detail="Folders cannot have initial content")
    if request.parent_id is not None and not request.parent_id.strip():
        raise HTTPException(status_code=400, detail="Parent folder ID cannot be empty")
    location = _resource_location(name, resource_type, request.parent_id)
    path = _resolve_document_path(location)
    if path.exists() or path.is_symlink():
        raise HTTPException(status_code=409, detail="A resource with this name already exists")

    resource_id = f"{resource_type}_{uuid4().hex}"
    created = False
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if resource_type == "folder":
            path.mkdir(exist_ok=False)
            created = True
            indexed_content = ""
        else:
            with path.open("x", encoding="utf-8", newline="") as stream:
                created = True
                stream.write(request.content)
                stream.flush()
                os.fsync(stream.fileno())
            indexed_content = request.content
        create_resource_record(
            resource_id, resource_type, name, location, request.parent_id, indexed_content
        )
    except ResourceNotFoundError:
        if created:
            try:
                path.rmdir() if resource_type == "folder" else path.unlink(missing_ok=True)
            except OSError as rollback_error:
                raise RecoveryRequiredError(
                    "Resource creation failed and filesystem rollback was incomplete"
                ) from rollback_error
        raise HTTPException(status_code=404, detail="Parent folder not found") from None
    except ResourceRelationshipError as exc:
        if created:
            try:
                path.rmdir() if resource_type == "folder" else path.unlink(missing_ok=True)
            except OSError as rollback_error:
                raise RecoveryRequiredError(
                    "Resource creation failed and filesystem rollback was incomplete"
                ) from rollback_error
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except Exception as operation_error:
        if created:
            try:
                path.rmdir() if resource_type == "folder" else path.unlink(missing_ok=True)
            except OSError as rollback_error:
                raise RecoveryRequiredError(
                    "Resource creation failed and filesystem rollback was incomplete"
                ) from rollback_error
        if isinstance(operation_error, RecoveryRequiredError):
            raise
        if isinstance(operation_error, PermissionError):
            raise HTTPException(status_code=403, detail="Resource storage is not accessible") from None
        if isinstance(operation_error, FileExistsError):
            raise HTTPException(status_code=409, detail="A resource with this name already exists") from None
        if isinstance(operation_error, OSError):
            raise HTTPException(status_code=500, detail="Resource could not be created") from None
        raise
    return {"id": resource_id, "type": resource_type, "name": name, "location": location}


def _folder_tree(entry):
    entry_id, entry_type, name, location, _parent_id, _metadata = entry
    folder_path = _resolve_document_path(location)
    if not folder_path.is_dir():
        raise HTTPException(status_code=404, detail="Folder exists in Index but could not be found in storage")
    children = get_children(entry_id)
    result_children = []
    for child in children:
        if child[1] == "folder":
            result_children.append(_folder_tree(child))
        else:
            result_children.append({"id": child[0], "type": child[1], "name": child[2], "location": child[3]})
    return {"id": entry_id, "type": entry_type, "name": name, "location": location, "children": result_children}


def read_resource(resource_id: str):
    entry = get_entry(resource_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Resource not found")
    if entry[1] == "folder":
        return _folder_tree(entry)
    return read_document(resource_id)


def edit_resource(resource_id: str, request: EditResourceRequest):
    entry = get_entry(resource_id)
    markdown_types = {"document", "project", "daily_log", "project_daily_log", "handoff"}
    if entry is None or entry[1] not in markdown_types:
        raise HTTPException(status_code=404, detail="Markdown resource not found")
    if not isinstance(request.content, str):
        raise HTTPException(status_code=400, detail="Markdown content must be text")
    path = _resolve_document_path(entry[3])
    state = {"old": None, "written": False}
    def write_markdown():
        if not path.is_file():
            raise HTTPException(status_code=404, detail="Markdown file could not be found in storage")
        with path.open("r", encoding="utf-8", newline="") as stream:
            old = stream.read()
        state["old"] = old
        new_content = request.content
        if request.mode == "append":
            separator = "" if not old or old.endswith("\n") else "\n"
            new_content = old + separator + request.content
        _atomic_write_text(path, new_content)
        state["written"] = True
        state["new"] = new_content
        return old
    def content_to_index(old_content):
        if request.mode == "replace":
            return request.content
        separator = "" if not old_content or old_content.endswith("\n") else "\n"
        return old_content + separator + request.content
    try:
        update_indexed_document_with_markdown(
            resource_id, entry[2], content_to_index, write_markdown
        )
    except Exception as operation_error:
        if state["written"]:
            try:
                _atomic_write_text(path, state["old"])
            except Exception as rollback_error:
                raise RecoveryRequiredError("Markdown edit failed and rollback was incomplete; recovery is required") from rollback_error
        if isinstance(operation_error, RecoveryRequiredError):
            raise
        if isinstance(operation_error, PermissionError):
            raise HTTPException(status_code=403, detail="Markdown storage is not accessible") from None
        if isinstance(operation_error, OSError):
            raise HTTPException(status_code=500, detail="Markdown edit failed") from None
        raise operation_error
    return {"id": entry[0], "type": entry[1], "name": entry[2], "location": entry[3], "content": state["new"]}


def _relocate_resource(resource_id: str, name: str, parent_id: str | None):
    entry = get_entry(resource_id)
    if entry is None or entry[1] not in {"folder", "document"}:
        raise HTTPException(status_code=404, detail="Resource not found")
    name = _validate_resource_name(name, entry[1])
    old_path = _resolve_deletion_path(entry[3])
    if old_path.is_symlink():
        raise HTTPException(status_code=403, detail="Resource symlink paths are forbidden")
    new_location = _resource_location(name, entry[1], parent_id)
    new_path = _resolve_document_path(new_location)
    if old_path == new_path:
        return {"id": entry[0], "type": entry[1], "name": name, "location": entry[3]}
    if new_path.exists() or new_path.is_symlink():
        raise HTTPException(status_code=409, detail="A resource with this name already exists")
    moved = {"value": False}
    def move_fs():
        new_path.parent.mkdir(parents=True, exist_ok=True)
        os.replace(old_path, new_path)
        moved["value"] = True
    try:
        rename_or_move_resource_record(resource_id, name, new_location, parent_id, move_fs)
    except ResourceNotFoundError:
        raise HTTPException(status_code=404, detail="Parent folder or resource not found") from None
    except ResourceRelationshipError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except Exception as operation_error:
        if moved["value"]:
            try:
                os.replace(new_path, old_path)
            except Exception as rollback_error:
                raise RecoveryRequiredError("Resource relocation failed and filesystem rollback was incomplete; recovery is required") from rollback_error
        if isinstance(operation_error, RecoveryRequiredError):
            raise
        if isinstance(operation_error, PermissionError):
            raise HTTPException(status_code=403, detail="Resource storage is not accessible") from None
        raise HTTPException(status_code=500, detail="Resource could not be relocated") from None
    return {"id": entry[0], "type": entry[1], "name": name, "location": new_location}


def delete_command(resource_id: str):
    entry = get_entry(resource_id)
    if entry is not None:
        return delete_resource(entry[1], resource_id)
    connection = get_connection()
    try:
        task = connection.execute("SELECT 1 FROM tasks WHERE id = ?", (resource_id,)).fetchone()
    finally:
        connection.close()
    if task is not None:
        return delete_resource("task", resource_id)
    raise HTTPException(status_code=404, detail="Resource not found")


class _StagedResourceFiles:
    def __init__(self):
        self.entry_ids = set()
        self._moves = []

    @staticmethod
    def _exists(path: Path) -> bool:
        return path.exists() or path.is_symlink()

    def stage(self, path: Path, *, directory: bool = False) -> None:
        if not self._exists(path):
            return
        if directory and not path.is_dir():
            raise HTTPException(
                status_code=409,
                detail="Project storage directory is not a directory",
            )
        if not directory and path.is_dir():
            raise HTTPException(
                status_code=409,
                detail="Indexed resource path is a directory",
            )

        staged_path = path.with_name(
            f".{path.name}.jarvis-delete-{uuid4().hex}"
        )
        os.replace(path, staged_path)
        self._moves.append((path, staged_path, directory))

    def restore(self) -> None:
        for original_path, staged_path, _directory in reversed(self._moves):
            if not self._exists(staged_path):
                continue
            if self._exists(original_path):
                raise FileExistsError(
                    f"Cannot restore staged resource over {original_path}"
                )
            os.replace(staged_path, original_path)

    def finalize(self) -> None:
        for _original_path, staged_path, directory in self._moves:
            if staged_path.is_symlink():
                staged_path.unlink(missing_ok=True)
            elif directory:
                shutil.rmtree(staged_path)
            else:
                staged_path.unlink(missing_ok=True)


def _stage_resource_storage(plan):
    staged = _StagedResourceFiles()
    rows_by_id = {row[0]: row for row in plan["entries"]}
    selected_ids = set(plan["entry_ids"])

    try:
        if plan["resource_type"] == "project":
            root_entry = plan["root_entry"]
            context_path = _resolve_deletion_path(root_entry[3])
            if context_path.name != "context.md":
                raise HTTPException(
                    status_code=409,
                    detail="Project context path is inconsistent",
                )
            project_directory = context_path.parent
            projects_root = Path(
                os.path.abspath(CORE_STORAGE_ROOT / "storage" / "projects")
            )
            try:
                relative_directory = project_directory.relative_to(projects_root)
            except ValueError:
                raise HTTPException(
                    status_code=403,
                    detail="Project storage path is forbidden",
                ) from None
            if not relative_directory.parts:
                raise HTTPException(
                    status_code=403,
                    detail="Project storage path is forbidden",
                )

            normalized_context = root_entry[3].replace("\\", "/")
            if Path(root_entry[3]).is_absolute():
                project_prefix = None
            else:
                project_prefix = normalized_context.rsplit("/", 1)[0].rstrip("/") + "/"

            for row in plan["entries"]:
                if row[1] == "daily_log" and _lexical_resource_path(
                    row[3]
                ).is_relative_to(project_directory):
                    raise ResourceRelationshipError(
                        "Global daily-log storage is inside the project directory"
                    )

            for row in plan["entries"]:
                if row[1] == "daily_log":
                    continue
                normalized_location = row[3].replace("\\", "/")
                belongs_by_path = bool(
                    project_prefix and normalized_location.startswith(project_prefix)
                )
                if not belongs_by_path:
                    candidate = _lexical_resource_path(row[3])
                    belongs_by_path = candidate.is_relative_to(project_directory)
                if belongs_by_path:
                    selected_ids.add(row[0])

            staged.entry_ids.update(selected_ids)
            outside_paths = {}
            for entry_id in selected_ids:
                row = rows_by_id.get(entry_id)
                if row is None:
                    continue
                lexical_path = _lexical_resource_path(row[3])
                if lexical_path.is_relative_to(project_directory):
                    continue
                path = _resolve_deletion_path(row[3])
                outside_paths.setdefault(os.path.normcase(str(path)), path)

            for path_key, path in outside_paths.items():
                for row in plan["entries"]:
                    if row[0] in selected_ids:
                        continue
                    try:
                        other_path = _resolve_deletion_path(row[3])
                    except HTTPException:
                        continue
                    if os.path.normcase(str(other_path)) == path_key:
                        raise ResourceRelationshipError(
                            "Project child storage is also referenced by an unrelated resource"
                        )
                staged.stage(path)

            staged.stage(project_directory, directory=True)
        elif plan["resource_type"] == "folder":
            root_entry = plan["root_entry"]
            path = _resolve_deletion_path(root_entry[3])
            try:
                if path.resolve() == CORE_STORAGE_ROOT.resolve():
                    raise ResourceRelationshipError(
                        "CoreStorage root cannot be deleted"
                    )
            except (OSError, RuntimeError):
                raise HTTPException(
                    status_code=403,
                    detail="Access to this resource path is forbidden",
                ) from None
            if path.is_symlink() or not path.is_dir():
                raise HTTPException(
                    status_code=404,
                    detail="Folder exists in Index but could not be found in storage",
                )
            indexed_paths = {os.path.normcase(os.path.abspath(path))}
            for entry_id in plan["entry_ids"]:
                if entry_id == root_entry[0]:
                    continue
                row = rows_by_id.get(entry_id)
                if row is None:
                    continue
                child_path = _resolve_deletion_path(row[3])
                if child_path == path or not child_path.is_relative_to(path):
                    raise ResourceRelationshipError(
                        "An indexed folder descendant points outside its parent storage"
                    )
                if not (child_path.exists() or child_path.is_symlink()):
                    raise ResourceRelationshipError(
                        "An indexed folder descendant is missing from storage"
                    )
                indexed_paths.add(os.path.normcase(os.path.abspath(child_path)))

            physical_paths = set()
            for current_root, directories, files in os.walk(path, followlinks=False):
                physical_paths.update(
                    os.path.normcase(os.path.abspath(Path(current_root) / child))
                    for child in directories + files
                )
            if physical_paths != indexed_paths - {os.path.normcase(os.path.abspath(path))}:
                raise ResourceRelationshipError(
                    "Folder storage contains unindexed resources and cannot be deleted safely"
                )
            staged.entry_ids.update(plan["entry_ids"])
            staged.stage(path, directory=True)
        elif plan["resource_type"] != "task":
            root_entry = plan["root_entry"]
            path = _resolve_deletion_path(root_entry[3])
            path_key = os.path.normcase(str(path))
            for row in plan["entries"]:
                if row[0] == root_entry[0]:
                    continue
                try:
                    other_path = _resolve_deletion_path(row[3])
                except HTTPException:
                    continue
                if os.path.normcase(str(other_path)) == path_key:
                    raise ResourceRelationshipError(
                        "Resource storage is also referenced by another indexed resource"
                    )
            staged.entry_ids.add(root_entry[0])
            staged.stage(path)
        return staged
    except BaseException:
        try:
            staged.restore()
        except Exception as restore_error:
            raise RecoveryRequiredError(
                "Resource deletion staging failed and filesystem rollback was "
                "incomplete; recovery is required"
            ) from restore_error
        raise


def delete_resource(resource_type: str, resource_id: str):
    supported_types = {
        "folder",
        "project",
        "task",
        "document",
        "handoff",
        "daily_log",
        "project_daily_log",
    }
    if resource_type not in supported_types:
        raise HTTPException(status_code=400, detail="Unsupported resource type")
    if not isinstance(resource_id, str) or not resource_id.strip():
        raise HTTPException(status_code=400, detail="Resource ID cannot be empty")

    try:
        return delete_resource_records(
            resource_type,
            resource_id,
            _stage_resource_storage,
        )
    except HTTPException:
        raise
    except ResourceNotFoundError:
        raise HTTPException(status_code=404, detail="Resource not found") from None
    except ResourceTypeMismatchError:
        raise HTTPException(status_code=404, detail="Resource not found") from None
    except ResourceRelationshipError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except PermissionError:
        raise HTTPException(
            status_code=403,
            detail="Resource storage is not accessible",
        ) from None
    except OSError:
        raise HTTPException(
            status_code=500,
            detail="Resource deletion failed",
        ) from None


def _cleanup_project_attempt_files(
    context_file: Path,
    context_file_created: bool,
    created_directories: list[Path],
) -> None:
    cleanup_errors = []

    if context_file_created:
        try:
            context_file.unlink()
        except FileNotFoundError:
            pass
        except OSError as exc:
            cleanup_errors.append(exc)

    for directory in reversed(created_directories):
        try:
            directory.rmdir()
        except FileNotFoundError:
            pass
        except OSError as exc:
            try:
                if directory.is_dir() and any(directory.iterdir()):
                    continue
            except OSError:
                pass
            cleanup_errors.append(exc)

    if cleanup_errors:
        raise RuntimeError("Project creation rollback was incomplete") from cleanup_errors[0]


def create_project(name: str):
    project_id = _validated_project_id(name)

    if get_project(project_id) is not None or get_entry(project_id) is not None:
        raise HTTPException(
            status_code=409,
            detail="Project already exists or its ID is already in use"
        )

    projects_root = CORE_STORAGE_ROOT / "storage" / "projects"
    project_folder = projects_root / name.replace(" ", "_")
    try:
        project_path_is_contained = project_folder.resolve().is_relative_to(
            projects_root.resolve()
        )
    except (OSError, RuntimeError, ValueError):
        raise HTTPException(
            status_code=409,
            detail="Project storage path is unavailable",
        ) from None

    if not project_path_is_contained:
        raise HTTPException(
            status_code=400,
            detail="Project name resolves outside the project storage directory",
        )

    if project_folder.exists() or project_folder.is_symlink():
        raise HTTPException(
            status_code=409,
            detail="Project storage path already exists",
        )

    context_file = project_folder / "context.md"
    created_directories = []
    context_file_created = False

    try:
        for directory in (
            CORE_STORAGE_ROOT,
            CORE_STORAGE_ROOT / "storage",
            projects_root,
        ):
            try:
                directory.mkdir()
            except FileExistsError:
                if not directory.is_dir():
                    raise NotADirectoryError("Project storage parent is not a directory")
            else:
                created_directories.append(directory)

        try:
            project_folder.mkdir(exist_ok=False)
        except FileExistsError as exc:
            raise HTTPException(
                status_code=409,
                detail="Project storage path already exists",
            ) from exc
        created_directories.append(project_folder)

        try:
            with context_file.open("x", encoding="utf-8") as context_stream:
                context_file_created = True
                context_stream.write(f"# {name}\n\nProject context goes here.\n")
        except FileExistsError as exc:
            raise HTTPException(
                status_code=409,
                detail="Project context file already exists",
            ) from exc
        context_content = context_file.read_text(encoding="utf-8")

        relative_location = context_file.relative_to(CORE_STORAGE_ROOT)
        location = str(relative_location).replace("\\", "/")
        create_project_bundle(
            project_id=project_id,
            name=name,
            status="active",
            created_at=datetime.now().isoformat(),
            location=location,
            content=context_content,
        )

    except BaseException as exc:
        if isinstance(exc, RecoveryRequiredError):
            raise
        try:
            _cleanup_project_attempt_files(
                context_file,
                context_file_created,
                created_directories,
            )
        except RuntimeError as rollback_error:
            raise RecoveryRequiredError(
                "Project creation failed and filesystem rollback was incomplete"
            ) from rollback_error

        if isinstance(exc, HTTPException):
            raise
        if isinstance(exc, (sqlite3.IntegrityError, FileExistsError)):
            detail = (
                "Project already exists or its ID is already in use"
                if isinstance(exc, sqlite3.IntegrityError)
                else "Project storage path already exists"
            )
            raise HTTPException(status_code=409, detail=detail) from exc
        if isinstance(exc, PermissionError):
            raise HTTPException(
                status_code=403,
                detail="Project storage is not accessible",
            ) from None
        if isinstance(exc, (FileNotFoundError, IsADirectoryError, NotADirectoryError)):
            raise HTTPException(
                status_code=409,
                detail="Project storage path is unavailable",
            ) from None

        raise

    return {
        "id": project_id,
        "type": "project",
        "name": name,
        "location": location,
    }


@app.get("/")
def root():
    return {"status": "Jarvis Core is running"}


def create_task(project_id: str, request: TaskCreateRequest):
    if not isinstance(project_id, str) or not project_id.strip():
        raise HTTPException(status_code=400, detail="Project ID cannot be empty")

    project = get_project(project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")

    task_id = f"task_{uuid4().hex}"
    timestamp = datetime.now().isoformat()

    try:
        create_task_record(
            task_id=task_id,
            project_id=project_id,
            name=request.name,
            description=request.description,
            parent_task_id=request.parent_task_id,
            created_at=timestamp,
            updated_at=timestamp,
        )
    except TaskProjectNotFoundError:
        # Recheck occurs inside the transaction to cover a project removed
        # between the API precheck and insertion.
        raise HTTPException(status_code=404, detail="Project not found") from None
    except TaskParentNotFoundError:
        raise HTTPException(
            status_code=404,
            detail="Parent task not found",
        ) from None
    except TaskParentProjectMismatchError:
        raise HTTPException(
            status_code=400,
            detail="Parent task must belong to the same project",
        ) from None
    except TaskIdConflictError:
        raise HTTPException(
            status_code=409,
            detail="Generated task ID is already in use",
        ) from None

    tasks = list_project_tasks(project_id)
    created_task = next(task for task in tasks if task["id"] == task_id)
    return created_task


@app.post(
    "/projects/{project_id}/tasks",
    response_model=TaskResponse,
    status_code=200,
)
def create_task_endpoint(project_id: str, request: TaskCreateRequest):
    return create_task(project_id, request)


def list_project_tasks(project_id: str):
    if not isinstance(project_id, str) or not project_id.strip():
        raise HTTPException(status_code=400, detail="Project ID cannot be empty")

    task_rows = get_tasks_for_project(project_id)
    if task_rows is None:
        raise HTTPException(status_code=404, detail="Project not found")

    parents = {task[0]: task[7] for task in task_rows}

    def get_level(task_id):
        level = 0
        current_id = task_id
        visited = set()

        while parents.get(current_id) is not None:
            if current_id in visited:
                raise HTTPException(
                    status_code=500,
                    detail="Task hierarchy contains a cycle",
                )

            visited.add(current_id)
            parent_id = parents[current_id]

            if parent_id not in parents:
                raise HTTPException(
                    status_code=500,
                    detail="Task hierarchy contains an invalid parent",
                )

            level += 1
            current_id = parent_id

        return level

    return [
        {
            "id": task[0],
            "project_id": task[1],
            "name": task[2],
            "description": task[3],
            "status": task[4],
            "created_at": task[5],
            "updated_at": task[6],
            "parent_task_id": task[7],
            "level": get_level(task[0]),
        }
        for task in task_rows
    ]


@app.get(
    "/projects/{project_id}/tasks",
    response_model=list[TaskResponse],
    status_code=200,
)
def list_project_tasks_endpoint(project_id: str):
    return list_project_tasks(project_id)


def update_task_status(task_id: str, request: TaskStatusUpdateRequest):
    if not isinstance(task_id, str) or not task_id.strip():
        raise HTTPException(status_code=400, detail="Task ID cannot be empty")

    updated_task = update_task_status_record(
        task_id=task_id,
        status=request.status,
        updated_at=datetime.now().isoformat(),
    )
    if updated_task is None:
        raise HTTPException(status_code=404, detail="Task not found")

    tasks = list_project_tasks(updated_task[1])
    updated_task_response = next(
        task for task in tasks if task["id"] == task_id
    )

    return updated_task_response


@app.put("/tasks/{task_id}/status", response_model=TaskResponse, status_code=200)
def update_task_status_endpoint(task_id: str, request: TaskStatusUpdateRequest):
    return update_task_status(task_id, request)


# Retained as internal helpers for legacy project/task data and migration tests;
# these are deliberately not registered as public HTTP routes.
def create_project_endpoint(name: str):
    return create_project(name)


def read(document_id: str):
    return read_document(document_id)


def find_and_read(name: str):
    try:
        entry = find_document(name)
    except AmbiguousEntryNameError:
        raise HTTPException(status_code=409, detail="Multiple documents match this name") from None
    if entry is None:
        raise HTTPException(status_code=404, detail="Document not found in Core Index")
    return read_document(entry[0])


def save_handoff_endpoint(request: HandoffSaveRequest):
    return save_handoff(request.title, request.content)


@app.post("/resources", response_model=ResourceResponse, status_code=200)
def create_resource_endpoint(request: CreateResourceRequest):
    return create_resource(request)


@app.get(
    "/resources/{resource_id}",
    response_model=MarkdownReadResponse | FolderReadResponse,
    response_model_exclude_none=True,
    status_code=200,
    responses={
        403: {"model": ErrorResponse, "description": "Access to the resource is forbidden"},
        404: {"model": ErrorResponse, "description": "Resource not found"},
    },
)
def read_resource_endpoint(resource_id: str):
    return read_resource(resource_id)


@app.put("/resources/{resource_id}", response_model=MarkdownReadResponse, status_code=200)
def edit_resource_endpoint(resource_id: str, request: EditResourceRequest):
    return edit_resource(resource_id, request)


@app.patch("/resources/{resource_id}/name", response_model=ResourceResponse, status_code=200)
def rename_resource_endpoint(resource_id: str, request: RenameResourceRequest):
    entry = get_entry(resource_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Resource not found")
    return _relocate_resource(resource_id, request.name, entry[4])


@app.patch("/resources/{resource_id}/location", response_model=ResourceResponse, status_code=200)
def move_resource_endpoint(resource_id: str, request: MoveResourceRequest):
    entry = get_entry(resource_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Resource not found")
    return _relocate_resource(resource_id, entry[2], request.parent_id)


@app.delete(
    "/resources/{resource_id}",
    response_model=DeleteResourceResponse,
    status_code=200,
    responses={
        400: {"model": ErrorResponse, "description": "Invalid resource identifier or type"},
        403: {"model": ErrorResponse, "description": "Resource storage is inaccessible"},
        404: {"model": ErrorResponse, "description": "Resource not found"},
        409: {"model": ErrorResponse, "description": "Deletion conflicts with resource relationships or protected storage"},
        500: {"model": ErrorResponse, "description": "Deletion failed or recovery is required"},
    },
)
def delete_command_endpoint(resource_id: str):
    return delete_command(resource_id)


@app.delete("/resources", include_in_schema=False)
def obsolete_resource_delete_endpoint():
    # The create route owns this path, so FastAPI otherwise returns 405 for
    # the retired body-based deletion interface. Keep it observably absent.
    raise HTTPException(status_code=404, detail="Not Found")


@app.get("/search/{query}", response_model=SearchCoreResponse, status_code=200)
def search(query: str):
    try:
        results = search_core(query)
    except InvalidSearchQuery as exc:
        raise HTTPException(
            status_code=400,
            detail="Invalid search query syntax"
        ) from exc

    return {
        "query": query,
        "results": [
            {
                "id": result[0],
                "type": result[1],
                "name": result[2],
                "location": result[3],
                "parent_id": result[4],
                "metadata": result[5]
            }
            for result in results
        ]
    }


def _openapi_with_runtime_validation_contract():
    if app.openapi_schema:
        return app.openapi_schema

    schema = get_openapi(
        title=app.title,
        version=app.version,
        openapi_version=app.openapi_version,
        routes=app.routes,
    )
    validation_error_response = {
        "description": "Invalid request parameters",
        "content": {
            "application/json": {
                "schema": {"$ref": "#/components/schemas/ErrorResponse"}
            }
        },
    }
    for path_item in schema["paths"].values():
        for operation in path_item.values():
            if not isinstance(operation, dict) or "responses" not in operation:
                continue
            if operation["responses"].pop("422", None) is not None:
                operation["responses"].setdefault(
                    "400", validation_error_response
                )

    app.openapi_schema = schema
    return app.openapi_schema


app.openapi = _openapi_with_runtime_validation_contract
