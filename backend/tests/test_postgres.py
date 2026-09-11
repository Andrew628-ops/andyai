"""Run the auth suite against a disposable PostgreSQL schema when a URL is supplied."""

import os
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from fastapi.testclient import TestClient

from app.config import Settings
import test_auth
import test_deployment


class PostgresFixture:
    def setUp(self):
        url = os.environ["ANDYAI_TEST_DATABASE_URL"]
        schema = "andyai_test_" + secrets.token_hex(12)
        with psycopg.connect(url) as connection:
            connection.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        def cleanup():
            with psycopg.connect(url) as connection:
                connection.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))
        self.addCleanup(cleanup)
        self.enterContext(patch("app.auth.connect_postgres", side_effect=lambda database_url: psycopg.connect(
            database_url, connect_timeout=10, row_factory=dict_row, options=f"-c search_path={schema}")))
        directory = self.enterContext(TemporaryDirectory())
        self.settings = Settings(database_path=Path(directory) / "unused.sqlite3", database_url=url, api_key="test-only")


@unittest.skipUnless(os.getenv("ANDYAI_TEST_DATABASE_URL"), "Set ANDYAI_TEST_DATABASE_URL to test PostgreSQL")
class PostgresAuthTests(PostgresFixture, test_auth.AuthTests):
    def setUp(self):
        super().setUp()
        self.app = self.make_app()
        self.client = self.enterContext(TestClient(self.app, headers=test_auth.HEADERS))


@unittest.skipUnless(os.getenv("ANDYAI_TEST_DATABASE_URL"), "Set ANDYAI_TEST_DATABASE_URL to test PostgreSQL")
class PostgresDeploymentTests(PostgresFixture, test_deployment.DeploymentTests):
    pass


if __name__ == "__main__":
    unittest.main()
