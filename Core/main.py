from pathlib import Path
import sqlite3

from fastapi import FastAPI, HTTPException

app = FastAPI(title="Jarvis Core")

CORE_ROOT = Path(__file__).parent
MARKDOWN_ROOT = CORE_ROOT / "storage" / "markdown"
DATABASE_PATH = CORE_ROOT / "index" / "core.db"


def find_document(name: str):
    connection = sqlite3.connect(DATABASE_PATH)

    result = connection.execute(
        """
        SELECT id, type, name, location
        FROM entries
        WHERE name = ?
        """,
        (name,)
    ).fetchone()

    connection.close()

    return result

def search_core(query: str):
    connection = sqlite3.connect(DATABASE_PATH)

    results = connection.execute(
        """
        SELECT
            entries.id,
            entries.type,
            entries.name,
            entries.location,
            entries.parent_id,
            entries.metadata
        FROM content_search
        JOIN entries
            ON content_search.entry_id = entries.id
        WHERE content_search MATCH ?
        """,
        (query,)
    ).fetchall()

    connection.close()

    return results

def read_document(document_id: str):
    connection = sqlite3.connect(DATABASE_PATH)

    result = connection.execute(
        """
        SELECT id, type, name, location
        FROM entries
        WHERE id = ?
        """,
        (document_id,)
    ).fetchone()

    connection.close()

    if result is None:
        raise HTTPException(
            status_code=404,
            detail="Document not found in Core Index"
        )

    entry_id, entry_type, entry_name, location = result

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

@app.get("/read/{document_id}")
def read(document_id: str):
    return read_document(document_id)

@app.get("/")
def root():
    return {"status": "Jarvis Core is running"}


@app.get("/find/{name}")
def find_and_read(name: str):
    entry = find_document(name)

    if entry is None:
        raise HTTPException(status_code=404, detail="Document not found in Core Index")

    entry_id, entry_type, entry_name, location = entry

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

@app.get("/search/{query}")
def search(query: str):
    results = search_core(query)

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