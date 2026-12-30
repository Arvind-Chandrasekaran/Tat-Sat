"""Builds a throwaway database from the real migrations. See README.md for starting Postgres."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import URL, create_engine, make_url, text

TESTS = Path(__file__).parent
DATABASE_FOLDER = TESTS.parents[1] / "database"
SERVER_URL = make_url(
    os.environ.get(
        "TEST_DATABASE_URL", "postgresql+psycopg://supabase_admin:test@localhost:55432/postgres"
    )
)
DATABASE = "post_creator_test"
PASSWORD = "test"

# Every run drops and recreates the database and two roles, so never allow a remote server.
if SERVER_URL.host not in ("localhost", "127.0.0.1"):
    raise SystemExit("TEST_DATABASE_URL must point to localhost.")


def url_for(role: str) -> URL:
    return SERVER_URL.set(username=role, password=PASSWORD, database=DATABASE)


def alembic(*arguments: str) -> None:
    # DATABASE_URL is always set here, so database/.env (the live project) is never used.
    url = url_for("postgres").render_as_string(hide_password=False)
    result = subprocess.run(
        [sys.executable, "-m", "alembic", *arguments],
        cwd=DATABASE_FOLDER,
        env={**os.environ, "DATABASE_URL": url},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.fixture(scope="session")
def migrated_database():
    server = create_engine(SERVER_URL, isolation_level="AUTOCOMMIT")
    with server.connect() as connection:
        for statement in (
            f"DROP DATABASE IF EXISTS {DATABASE} WITH (FORCE)",
            "DROP ROLE IF EXISTS post_creator",
            "DROP ROLE IF EXISTS postgres",
            "DROP ROLE IF EXISTS service_role",
            "CREATE ROLE service_role NOLOGIN BYPASSRLS",
            f"CREATE ROLE postgres LOGIN CREATEDB CREATEROLE BYPASSRLS PASSWORD '{PASSWORD}'",
            f"CREATE DATABASE {DATABASE} OWNER postgres",
        ):
            connection.execute(text(statement))
    server.dispose()

    admin = create_engine(SERVER_URL.set(database=DATABASE))
    with admin.begin() as connection:
        connection.exec_driver_sql((TESTS / "supabase_stub.sql").read_text())
    admin.dispose()

    alembic("upgrade", "head")
    set_service_password()


def set_service_password() -> None:
    # On the live project this is done by hand.
    engine = create_engine(url_for("postgres"))
    with engine.begin() as connection:
        connection.execute(text(f"ALTER ROLE post_creator PASSWORD '{PASSWORD}'"))
    engine.dispose()


@pytest.fixture
def owner(migrated_database):
    """Engine for the migration owner. Tables start empty in every test."""
    engine = create_engine(url_for("postgres"))
    with engine.begin() as connection:
        connection.execute(text("TRUNCATE auth.users CASCADE"))
    yield engine
    engine.dispose()


@pytest.fixture
def service(owner):
    """Engine for the restricted role the service uses."""
    engine = create_engine(url_for("post_creator"))
    yield engine
    engine.dispose()
