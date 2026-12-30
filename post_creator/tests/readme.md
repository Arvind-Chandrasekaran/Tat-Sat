# Post Creator tests

The tests run against a throwaway local Postgres and local imitations of
Supabase Auth and Storage. They never contact the live Supabase project, and
they ignore your `.env`.

## Run the tests

You need Docker running and the packages installed
(`.venv/bin/pip install -r requirements-dev.txt`). Run everything from
`post_creator/`.

**1. Start the database**

```bash
docker run -d --name post-creator-auth-db -p 127.0.0.1:55437:5432 \
  -e POSTGRES_USER=supabase_admin -e POSTGRES_PASSWORD=test pgvector/pgvector:pg17
```

Downloads the Postgres 17 image if needed and starts a container from it, on
port 55437 and reachable only from your machine. The image includes pgvector,
which the migrations need. Wait a few seconds before the next step.

**2. Run the tests**

```bash
.venv/bin/python -m pytest
```

The full run takes about 3 minutes. To run one file, add its path, for example
`tests/routes/test_posts.py`. `test_app.py` and `core/test_config.py` don't need the
database.

**3. Delete the database**

```bash
docker rm -f -v post-creator-auth-db
```

Stops the container and deletes it with its data. You can also keep it for the
next run: each run rebuilds the test database.

## How the database schema is created

The container starts empty. The first test that needs the database triggers
`build_database()` in `tests/support/database.py`, which:

1. Drops any old `post_creator_test` database and creates a new one.
2. Creates the `postgres` and `service_role` roles, which Supabase normally provides.
3. Adds minimal stand-ins for other Supabase parts: the `vector` extension,
   `auth.users` and `storage.objects`.
4. Runs the real Alembic migrations from `database/`, which create the `domain`
   tables and the restricted `post_creator` role.
5. Gives `post_creator` a test password. The service connects as this role, so
   the tests run with its real permissions.

It refuses any database address that isn't on your machine.

## What each file does

The test folders mirror `app/`. Shared helpers are in `support/`.

| Test file | What it checks |
| --- | --- |
| `test_app.py` | Health check, API docs path, the shared error format, and the request size limit |
| `core/test_config.py` | Missing or bad settings stop startup without revealing secrets |
| `security/test_auth.py` | Forged, expired or invalid tokens; inactive users; key caching; database and key outages |
| `routes/test_media.py` | Upload URLs: correct path, login required, Storage outages, no leaked secrets |
| `routes/test_posts.py` | Creating posts: validation, parents, media, retries, simultaneous requests, rollback |

| Support file | What it provides |
| --- | --- |
| `conftest.py` | Shared fixtures: settings, test client, users and signing key |
| `support/database.py` | Builds the test database |
| `support/auth_fakes.py` | Test tokens and a fake public key endpoint |
| `support/storage_fakes.py` | A fake Supabase Storage server |

