from pathlib import Path

from datetime import datetime

from contextlib import asynccontextmanager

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
    project_id = "project_" + name.lower().replace(" ", "_")

    if get_project(project_id) is not None:
        raise HTTPException(
            status_code=409,
            detail="Project already exists"
        )

    created_at = datetime.now().isoformat()

    create_project_record(
        project_id=project_id,
        name=name,
        status="active",
        created_at=created_at
    )

    project_folder = (
        CORE_ROOT
        / "storage"
        / "projects"
        / name.replace(" ", "_")
    )

    project_folder.mkdir(parents=True, exist_ok=True)

    context_file = project_folder / "context.md"

    if not context_file.exists():
        context_file.write_text(
            f"# {name}\n\nProject context goes here.\n",
            encoding="utf-8"
        )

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
