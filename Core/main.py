from pathlib import Path

from datetime import datetime

from contextlib import asynccontextmanager
import sqlite3

from fastapi import FastAPI, HTTPException

from index.database import (
    InvalidSearchQuery,
    add_entry,
    index_document,
    get_entry,
    search_index,
    find_entry_by_name,
    create_project_record,
    get_project,
    initialize_database
)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    initialize_database()
    yield


app = FastAPI(title="Jarvis Core", lifespan=lifespan)

CORE_ROOT = Path(__file__).parent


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

    file_path = CORE_ROOT / location

    if not file_path.exists():
        raise HTTPException(
            status_code=404,
            detail="Document exists in Index but could not be found in storage"
        )

    content = file_path.read_text(encoding="utf-8")

    return {
        "id": entry_id,
        "type": entry_type,
        "name": entry_name,
        "location": location,
        "content": content
    }


def create_project(name: str):
    project_id = _validated_project_id(name)

    if get_project(project_id) is not None or get_entry(project_id) is not None:
        raise HTTPException(
            status_code=409,
            detail="Project already exists or its ID is already in use"
        )

    projects_root = CORE_ROOT / "storage" / "projects"
    project_folder = projects_root / name.replace(" ", "_")
    if not project_folder.resolve().is_relative_to(projects_root.resolve()):
        raise HTTPException(
            status_code=400,
            detail="Project name resolves outside the project storage directory",
        )

    if project_folder.exists() or project_folder.is_symlink():
        raise HTTPException(
            status_code=409,
            detail="Project storage path already exists",
        )

    created_at = datetime.now().isoformat()

    try:
        create_project_record(
            project_id=project_id,
            name=name,
            status="active",
            created_at=created_at
        )
    except sqlite3.IntegrityError as exc:
        raise HTTPException(
            status_code=409,
            detail="Project already exists or its ID is already in use",
        ) from exc

    try:
        project_folder.mkdir(parents=True, exist_ok=False)
    except FileExistsError as exc:
        raise HTTPException(
            status_code=409,
            detail="Project storage path already exists",
        ) from exc

    context_file = project_folder / "context.md"

    try:
        with context_file.open("x", encoding="utf-8") as context_stream:
            context_stream.write(f"# {name}\n\nProject context goes here.\n")
    except FileExistsError as exc:
        raise HTTPException(
            status_code=409,
            detail="Project context file already exists",
        ) from exc

    relative_location = context_file.relative_to(CORE_ROOT)

    add_entry(
        entry_id=project_id,
        entry_type="project",
        name=name,
        location=str(relative_location).replace("\\", "/")
    )

    index_document(
        entry_id=project_id,
        name=name,
        content=context_file.read_text(encoding="utf-8")
    )

    return {
        "id": project_id,
        "type": "project",
        "name": name,
        "location": str(relative_location).replace("\\", "/")
    }


@app.get("/")
def root():
    return {"status": "Jarvis Core is running"}


@app.post("/projects")
def create_project_endpoint(name: str):
    return create_project(name)


@app.get("/read/{document_id}")
def read(document_id: str):
    return read_document(document_id)


@app.get("/find/{name}")
def find_and_read(name: str):
    entry = find_document(name)

    if entry is None:
        raise HTTPException(
            status_code=404,
            detail="Document not found in Core Index"
        )

    return read_document(entry[0])


@app.get("/search/{query}")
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
