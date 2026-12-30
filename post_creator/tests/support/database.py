"""A throwaway local Postgres, built from the real migrations in database/.

Start the server with:

    docker run -d --name post-creator-auth-db -p 127.0.0.1:55437:5432 \
      -e POSTGRES_USER=supabase_admin -e POSTGRES_PASSWORD=test pgvector/pgvector:pg17
"""

import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import psycopg
from sqlalchemy.engine import URL, make_url

DATABASE_DIR = Path(__file__).resolve().parents[3] / "database"
ADMIN_URL = os.environ.get(
    "TEST_DATABASE_ADMIN_URL",
    "postgresql://supabase_admin:test@127.0.0.1:55437/postgres",
)
NAME = "post_creator_test"
PASSWORD = "test"

# The parts of Supabase that the migrations expect to find.
SUPABASE_STUB = """
CREATE SCHEMA extensions;
CREATE EXTENSION vector WITH SCHEMA extensions;
CREATE SCHEMA auth;
CREATE TABLE auth.users (
    id uuid PRIMARY KEY,
    email text,
    raw_user_meta_data jsonb,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE SCHEMA storage;
CREATE TABLE storage.objects (id uuid PRIMARY KEY, bucket_id text, name text);
GRANT USAGE ON SCHEMA extensions, auth, storage TO postgres;
GRANT ALL ON auth.users TO postgres;
ALTER TABLE storage.objects OWNER TO postgres;
"""


@dataclass
class LocalDatabase:
    admin_url: str
    service_url: str

    def admin(self) -> psycopg.Connection:
        return psycopg.connect(self.admin_url, autocommit=True)


def _local_url() -> URL:
    """The admin URL, refusing anything that could reach another machine."""
    url = make_url(ADMIN_URL)
    # A query string can override the host.
    if url.host not in {"127.0.0.1", "localhost", "::1"} or url.query:
        raise RuntimeError("TEST_DATABASE_ADMIN_URL must point at this machine.")
    # libpq also reads these, and PGHOSTADDR overrides the host.
    for name in ("PGHOSTADDR", "PGSERVICE", "PGSERVICEFILE"):
        os.environ.pop(name, None)
    return url


def _render(url: URL) -> str:
    return url.render_as_string(hide_password=False)


def build_database() -> LocalDatabase:
    url = _local_url()
    with psycopg.connect(_render(url), autocommit=True, connect_timeout=5) as server:
        server.execute(f"DROP DATABASE IF EXISTS {NAME} WITH (FORCE)")
        # Roles belong to the server, so they outlive the database.
        server.execute("DROP ROLE IF EXISTS post_creator")
        for role, options in (
            ("postgres", f"LOGIN CREATEROLE PASSWORD '{PASSWORD}'"),
            ("service_role", "NOLOGIN"),
        ):
            query = "SELECT 1 FROM pg_roles WHERE rolname = %s"
            if not server.execute(query, [role]).fetchone():
                server.execute(f"CREATE ROLE {role} {options}")
        server.execute(f"CREATE DATABASE {NAME}")
        server.execute(f"GRANT ALL ON DATABASE {NAME} TO postgres")

    admin_url = _render(url.set(database=NAME))
    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute(SUPABASE_STUB)

    _migrate(url.set(database=NAME, username="postgres", password=PASSWORD))

    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute(f"ALTER ROLE post_creator PASSWORD '{PASSWORD}'")
    service = url.set(database=NAME, username="post_creator", password=PASSWORD)
    return LocalDatabase(admin_url=admin_url, service_url=_render(service))


def _migrate(url: URL) -> None:
    # DATABASE_URL must be set: alembic falls back to database/.env, the live database.
    env = os.environ | {
        "DATABASE_URL": _render(url),
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", "alembic.ini", "upgrade", "head"],
        cwd=DATABASE_DIR,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    if result.returncode:
        raise RuntimeError(f"Migrations failed:\n{result.stderr}")
