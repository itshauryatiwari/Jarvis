"""Canonical paths for Jarvis Core code and persistent storage."""

from pathlib import Path
from zoneinfo import ZoneInfo


CORE_ROOT = Path(__file__).resolve().parent
JARVIS_ROOT = CORE_ROOT.parent
CORE_STORAGE_ROOT = JARVIS_ROOT / "CoreStorage"

DATABASE_DIRECTORY = CORE_STORAGE_ROOT / "index"
DATABASE_PATH = DATABASE_DIRECTORY / "core.db"
STORAGE_DIRECTORY = CORE_STORAGE_ROOT / "storage"
PROJECTS_DIRECTORY = STORAGE_DIRECTORY / "projects"
MARKDOWN_DIRECTORY = STORAGE_DIRECTORY / "markdown"
BACKUPS_DIRECTORY = CORE_STORAGE_ROOT / "backups"
LOCAL_TIMEZONE = ZoneInfo("Asia/Kolkata")


def initialize_storage_directories(storage_root: Path = CORE_STORAGE_ROOT) -> None:
    """Create the standard persistent-storage directory structure."""
    for directory in (
        storage_root / "index",
        storage_root / "storage" / "projects",
        storage_root / "storage" / "markdown",
        storage_root / "backups",
    ):
        directory.mkdir(parents=True, exist_ok=True)
