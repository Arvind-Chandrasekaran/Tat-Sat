# Database

The database runs on Supabase. Its structure is versioned here with Alembic, and
`models.py` holds the SQLAlchemy models. Run every command from this folder.

| Path | What it is |
| --- | --- |
| `models.py` | SQLAlchemy models for the `domain` schema |
| `alembic/versions/` | The migrations, one file per change. It shows all the versions database schemas that existed stamp 0001 is the first baseline that was added from the manual edit done on dashboard|
| `alembic/env.py` | Connects using `DATABASE_URL`; limits Alembic to our schemas. `DATABASE_URL` is the direct connection by passing the postgREST API / data API. This direct connection is not HTTP but built using tcp sockets  |
| `schema.sql` | Generated snapshot of the full structure, for review and drift checks |
| `dump_schema.sh` | Produces that snapshot from a live database. Used to compare and/or updates schema.sql (read-only, needs Docker) |

## Setup

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env
```

Put the **Session pooler** connection string (Supabase dashboard > Connect) in `.env`.
That file is git-ignored; never commit it.


## Connect the existing Supabase database (once)

The live database already has the tables, so the baseline is *stamped*, not run.

1. Compare it with Git. No output means they match:

   ```bash
   ./dump_schema.sh | diff schema.sql -
   ```

   If there are differences, fix the baseline and models first. Do not stamp.

2. Record the baseline as applied, then confirm:

   ```bash
   .venv/bin/alembic stamp 0001
   .venv/bin/alembic check
   ```

For a new, empty Supabase project, run `.venv/bin/alembic upgrade head` instead. Storage
buckets are data, not structure: create the `post_media` bucket by hand there.

## Make a change

1. Edit `models.py`.
2. Generate the migration: `.venv/bin/alembic revision --autogenerate -m "add bio to users"`
3. Read and correct the generated file. Autogenerate does **not** see:
   - functions, triggers, row level security, grants and policies
   - new values in an existing enum
   - changed check constraints
   - renames (it writes a drop and an add, which loses the data)

   Write these with `op.execute(...)`. Every new table needs
   `ALTER TABLE domain.x ENABLE ROW LEVEL SECURITY` and any grants it requires.
4. Preview the SQL, starting from the revision `alembic current` shows:
   `.venv/bin/alembic upgrade <current>:head --sql`
5. Apply it: `.venv/bin/alembic upgrade head`
6. Refresh the snapshot: `./dump_schema.sh > schema.sql`
7. Commit the model, migration and snapshot together.

`.venv/bin/alembic downgrade -1` undoes the last migration. The baseline refuses to be undone.

## Set the password of a service role

Migrations create service roles such as `post_creator` without a password, so no secret
reaches Git. After applying the migration, open `psql` with the connection string from
`.env` and run `\password post_creator`. It asks for the password and sends only its hash.

The service then connects through the session pooler as `post_creator.<project-ref>`.

## Compare the live database with local

Both commands only read from the database at `DATABASE_URL`.

Full comparison, including functions, triggers, row level security, grants and policies
(needs Docker). No output and no error means they match:

```bash
./dump_schema.sh | diff schema.sql -
```

Lines starting with `<` are only in Git (`schema.sql`). Lines starting with `>` are only in
the live database.

Quick comparison of `models.py` with the database (tables, columns, keys; no Docker):

```bash
.venv/bin/alembic check
```

After applying a migration, update the snapshot. (must be done manually after migration):

```bash
./dump_schema.sh > schema.sql
```

## Rules

- Do not change the structure in the Supabase dashboard or with `supabase db push`.
  Alembic will not know about it.
- Never edit a migration that has been applied. Add a new one.
- To manage another schema, add it to `MANAGED_SCHEMAS` in `alembic/env.py`.
