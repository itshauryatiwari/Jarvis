import asyncio
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.exceptions import RequestValidationError

import index.database as database
import main


class ApiErrorTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        temporary_root = Path(self.temporary_directory.name)
        self.core_root = temporary_root / "core"
        self.core_root.mkdir()
        self.database_path_patch = patch.object(
            database, "DATABASE_PATH", temporary_root / "test-core.db"
        )
        self.core_root_patch = patch.object(main, "CORE_ROOT", self.core_root)
        self.storage_root_patch = patch.object(
            main, "CORE_STORAGE_ROOT", temporary_root / "CoreStorage"
        )
        self.database_path_patch.start()
        self.core_root_patch.start()
        self.storage_root_patch.start()
        database.initialize_database()

    def tearDown(self):
        self.core_root_patch.stop()
        self.storage_root_patch.stop()
        self.database_path_patch.stop()
        self.temporary_directory.cleanup()

    def add_document(self, document_id, location):
        database.add_entry(
            entry_id=document_id,
            entry_type="document",
            name=document_id,
            location=location,
        )

    def test_root_route_keeps_success_response(self):
        self.assertEqual(main.root(), {"status": "Jarvis Core is running"})

    def test_project_route_keeps_success_response_shape(self):
        response = main.create_project_endpoint("Route Project")

        self.assertEqual(
            set(response),
            {"id", "type", "name", "location"},
        )
        self.assertEqual(response["id"], "project_route_project")
        self.assertEqual(response["type"], "project")
        self.assertEqual(response["name"], "Route Project")
        self.assertTrue((main.CORE_STORAGE_ROOT / response["location"]).is_file())

    def test_read_and_find_missing_documents_return_404(self):
        for route_call in (main.read, main.find_and_read):
            with self.subTest(route=route_call.__name__):
                with self.assertRaises(HTTPException) as raised:
                    route_call("missing_document")
                self.assertEqual(raised.exception.status_code, 404)

    def test_indexed_document_with_missing_file_returns_404(self):
        self.add_document("missing_file", "storage/markdown/missing.md")

        with self.assertRaises(HTTPException) as raised:
            main.read("missing_file")

        self.assertEqual(raised.exception.status_code, 404)
        self.assertEqual(
            raised.exception.detail,
            "Document exists in Index but could not be found in storage",
        )

    def test_find_unique_exact_name_returns_the_matching_document(self):
        document_path = main.CORE_STORAGE_ROOT / "storage" / "markdown" / "unique.md"
        document_path.parent.mkdir(parents=True)
        document_path.write_text("unique document content", encoding="utf-8")
        database.add_entry(
            entry_id="unique_document",
            entry_type="document",
            name="Unique exact name",
            location="storage/markdown/unique.md",
        )

        response = main.find_and_read("Unique exact name")

        self.assertEqual(response["id"], "unique_document")
        self.assertEqual(response["content"], "unique document content")

    def test_find_duplicate_exact_name_returns_409_ambiguity(self):
        for document_id, location in (
            ("duplicate_document_one", "storage/markdown/duplicate-one.md"),
            ("duplicate_document_two", "storage/markdown/duplicate-two.md"),
        ):
            database.add_entry(
                entry_id=document_id,
                entry_type="document",
                name="Duplicate exact name",
                location=location,
            )

        with self.assertRaises(HTTPException) as raised:
            main.find_and_read("Duplicate exact name")

        self.assertEqual(raised.exception.status_code, 409)
        self.assertEqual(
            raised.exception.detail,
            "Multiple documents match this name",
        )

    def test_find_missing_exact_name_preserves_not_found_response(self):
        with self.assertRaises(HTTPException) as raised:
            main.find_and_read("Missing exact name")

        self.assertEqual(raised.exception.status_code, 404)
        self.assertEqual(
            raised.exception.detail,
            "Document not found in Core Index",
        )

    def test_document_read_permission_error_returns_generic_403(self):
        document_path = main.CORE_STORAGE_ROOT / "storage" / "markdown" / "denied.md"
        document_path.parent.mkdir(parents=True)
        document_path.write_text("temporary test content", encoding="utf-8")
        self.add_document("denied_document", "storage/markdown/denied.md")

        with patch.object(Path, "read_text", side_effect=PermissionError):
            with self.assertRaises(HTTPException) as raised:
                main.read("denied_document")

        self.assertEqual(raised.exception.status_code, 403)
        self.assertEqual(raised.exception.detail, "Access to this document is forbidden")
        self.assertNotIn(str(self.core_root), raised.exception.detail)

    def test_project_storage_permission_error_returns_403_without_database_record(self):
        original_mkdir = Path.mkdir

        def deny_core_storage_root(path, *args, **kwargs):
            if path == main.CORE_STORAGE_ROOT:
                raise PermissionError("simulated CoreStorage permission denial")
            return original_mkdir(path, *args, **kwargs)

        with patch.object(Path, "mkdir", new=deny_core_storage_root):
            with self.assertRaises(HTTPException) as raised:
                main.create_project_endpoint("Blocked Project")

        self.assertEqual(raised.exception.status_code, 403)
        self.assertEqual(raised.exception.detail, "Project storage is not accessible")
        self.assertTrue(database.DATABASE_PATH.is_file())
        self.assertIsNone(database.get_project("project_blocked_project"))

    def test_request_validation_uses_consistent_400_response(self):
        error = RequestValidationError(
            [{"loc": ("query", "name"), "msg": "Field required", "type": "missing"}]
        )
        handler = main.app.exception_handlers[RequestValidationError]
        response = asyncio.run(handler(None, error))

        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            json.loads(response.body.decode("utf-8")),
            {"detail": "Invalid request parameters"},
        )

    def test_recovery_required_errors_return_http_500_with_marker(self):
        handler = main.app.exception_handlers[main.RecoveryRequiredError]

        response = asyncio.run(
            handler(None, main.RecoveryRequiredError("transaction rollback failed"))
        )

        self.assertEqual(response.status_code, 500)
        self.assertEqual(
            json.loads(response.body.decode("utf-8")),
            {"detail": "Recovery required: transaction rollback failed"},
        )

    def test_unexpected_database_errors_are_not_converted_to_client_errors(self):
        with patch.object(
            main,
            "get_entry",
            side_effect=sqlite3.OperationalError("database is locked"),
        ):
            with self.assertRaises(sqlite3.OperationalError):
                main.read("some_document")


if __name__ == "__main__":
    unittest.main()
