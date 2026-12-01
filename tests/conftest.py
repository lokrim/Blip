import os
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo

OWNER_PASSWORD = "blip-test-password"


@pytest.fixture
def test_database(monkeypatch):
    database_url = os.environ.get("TEST_DATABASE_URL")
    if not database_url or database_url == os.environ.get("DATABASE_URL"):
        pytest.fail("Set TEST_DATABASE_URL to a separate Postgres test database.")

    schema = f"blip_test_{uuid4().hex}"
    with psycopg.connect(database_url, autocommit=True) as connection:
        connection.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        monkeypatch.setenv(
            "DATABASE_URL",
            make_conninfo(database_url, options=f"-c search_path={schema}"),
        )
        monkeypatch.setenv("OWNER_PASSWORD", OWNER_PASSWORD)
        try:
            yield
        finally:
            connection.execute(
                sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema))
            )
