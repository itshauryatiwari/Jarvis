# Jarvis Core V0

Jarvis Core V0 is a local FastAPI application backed by SQLite/FTS5 and Markdown storage. The ASGI application is `main:app` in the project root.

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

The suite uses Python's built-in `unittest` discovery. Database-backed tests point `index.database.DATABASE_PATH` to temporary databases. Tests that exercise storage or project creation use temporary Core roots and temporary Markdown files. They do not use the real `index/core.db` or existing Core Markdown files.

## Start the local API

From the Core project directory, run:

```powershell
.\.venv\Scripts\python.exe -m uvicorn main:app --app-dir . --reload
```

The FastAPI lifespan initializes the configured database when the application starts. Use the existing Core database only when intentionally running the application, not when running tests.
