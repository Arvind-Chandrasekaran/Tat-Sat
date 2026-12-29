"""Tests run against a real, throwaway Postgres built by the project's own migrations."""

import asyncio
import subprocess
import sys
import uuid
from pathlib import Path

import pixeltable_pgserver
import pytest
from sqlalchemy import create_engine, make_url, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

DATABASE_DIR = Path(__file__).resolve().parents[2] / "database"

# The parts of Supabase the migrations depend on but do not create.
SUPABASE_STUBS = """
CREATE ROLE service_role;
CREATE SCHEMA extensions;
CREATE SCHEMA auth;
CREATE TABLE auth.users (
    id uuid PRIMARY KEY, email text, raw_user_meta_data jsonb,
    created_at timestamptz DEFAULT now()
);
CREATE SCHEMA storage;
CREATE TABLE storage.objects (bucket_id text, name text, metadata jsonb);
"""


@pytest.fixture(scope="session")
def database_url(tmp_path_factory):
    server = pixeltable_pgserver.get_server(tmp_path_factory.mktemp("pg"), cleanup_mode="stop")
    url = make_url(server.get_uri()).set(drivername="postgresql+psycopg")
    engine = create_engine(url, poolclass=NullPool)
    with engine.begin() as connection:
        connection.exec_driver_sql(SUPABASE_STUBS)
    # Render the migrations to SQL so one line can be left out: no table uses pgvector yet,
    # and the binary bundled with the test server crashes on some CPUs.
    migrations = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head", "--sql"],
        cwd=DATABASE_DIR,
        env={"DATABASE_URL": url.render_as_string(hide_password=False), "PATH": "/usr/bin:/bin"},
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "\n".join(l for l in migrations.splitlines() if "CREATE EXTENSION" not in l)
            .replace("%", "%%")
        )
    yield url
    server.cleanup()


@pytest.fixture
def sessions(database_url):
    # NullPool: every test runs its own event loop, so connections must not be reused.
    engine = create_async_engine(database_url, poolclass=NullPool)
    yield async_sessionmaker(engine, expire_on_commit=False)


@pytest.fixture
def sql(database_url):
    """Run setup or assertion SQL directly, outside the code under test."""
    engine = create_engine(database_url, poolclass=NullPool)

    def run(statement, **params):
        with engine.begin() as connection:
            result = connection.execute(text(statement), params)
            return result.all() if result.returns_rows else []

    return run


@pytest.fixture
def make_user(sql):
    def make(status="active"):
        user_id = uuid.uuid4()
        # The signup trigger creates the matching domain.users row.
        sql("INSERT INTO auth.users (id, email) VALUES (:id, :email)",
            id=user_id, email=f"{user_id}@example.com")
        sql("UPDATE domain.users SET status = :status WHERE id = :id",
            status=status, id=user_id)
        return user_id

    return make


@pytest.fixture
def make_media(sql):
    def make(user_id, mimetype="image/png"):
        media_id = uuid.uuid4()
        sql("INSERT INTO storage.objects (bucket_id, name, metadata) "
            "VALUES ('post_media', :name, jsonb_build_object('mimetype', CAST(:m AS text)))",
            name=f"{user_id}/{media_id}", m=mimetype)
        return media_id

    return make


@pytest.fixture
def run_async():
    return asyncio.run
