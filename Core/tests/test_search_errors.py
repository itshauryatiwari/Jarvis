import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

import index.database as database
import main


class SearchQueryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp_directory = tempfile.TemporaryDirectory()
        cls.original_database_path = database.DATABASE_PATH
        cls.original_core_root = main.CORE_ROOT
        database.DATABASE_PATH = Path(cls.temp_directory.name) / "test-core.db"
        main.CORE_ROOT = Path(cls.temp_directory.name) / "core"
        main.CORE_ROOT.mkdir()
        database.initialize_database()
        database.add_entry(
            entry_id="test_doc_001",
            entry_type="document",
            name="Alpha Guide",
            location="storage/alpha.md",
        )
        database.index_document(
            entry_id="test_doc_001",
            name="Alpha Guide",
            content="alpha guide content",
        )

    @classmethod
    def tearDownClass(cls):
        database.DATABASE_PATH = cls.original_database_path
        main.CORE_ROOT = cls.original_core_root
        cls.temp_directory.cleanup()

    def test_normal_search_still_returns_matching_entry(self):
        response = main.search("alpha")

        self.assertEqual(response["query"], "alpha")
        self.assertEqual([entry["id"] for entry in response["results"]], ["test_doc_001"])

    def test_bare_hyphenated_markdown_term_is_searchable(self):
        database.add_entry(
            entry_id="hyphenated_doc",
            entry_type="document",
            name="Hyphenated note",
            location="storage/hyphenated.md",
        )
        database.index_document(
            entry_id="hyphenated_doc",
            name="Hyphenated note",
            content="append-only marker",
        )

        response = main.search("append-only")

        self.assertEqual(response["query"], "append-only")
        self.assertEqual([entry["id"] for entry in response["results"]], ["hyphenated_doc"])

    def test_malformed_fts_query_becomes_http_400(self):
        with self.assertRaises(HTTPException) as raised:
            main.search('"')

        self.assertEqual(raised.exception.status_code, 400)
        self.assertEqual(raised.exception.detail, "Invalid search query syntax")

    def test_unrelated_database_error_is_not_converted_to_http_400(self):
        with patch.object(
            database,
            "get_connection",
            side_effect=lambda: sqlite3.connect(":memory:"),
        ):
            with self.assertRaises(sqlite3.OperationalError) as raised:
                main.search("alpha")

        self.assertIn("no such table", str(raised.exception).lower())


if __name__ == "__main__":
    unittest.main()
