#!/usr/bin/env bash
# Print the structure (no rows) of everything we own in the database at DATABASE_URL.
# Read-only. Usage: ./dump_schema.sh | diff schema.sql -
set -euo pipefail
cd "$(dirname "$0")"

if [[ -z "${DATABASE_URL:-}" && -f .env ]]; then
  DATABASE_URL=$(.venv/bin/python -c 'from dotenv import dotenv_values; print(dotenv_values(".env").get("DATABASE_URL") or "")')
fi
: "${DATABASE_URL:?DATABASE_URL is not set. Copy .env.example to .env}"
export DATABASE_URL

docker run --rm -i --network host -e DATABASE_URL postgres:17-alpine sh -eu <<'SH' |
# Every non-empty schema that is not Supabase's, so a schema missing from Git shows up too.
schemas=$(psql "$DATABASE_URL" -XAtq -v ON_ERROR_STOP=1 -c "
  select nspname from pg_namespace n
  where nspname !~ '^(pg_|_|supabase_)'
    and nspname not in ('information_schema','auth','storage','realtime','extensions','graphql',
      'graphql_public','pgbouncer','vault','net','cron','pgmq','pgsodium','pgsodium_masks','migrations')
    and (nspname <> 'public'
      or exists (select from pg_class where relnamespace = n.oid)
      or exists (select from pg_proc where pronamespace = n.oid))
  order by 1")
set --
for s in $schemas; do set -- "$@" "--schema=$s"; done
# No matching schema means no dump: without --schema, pg_dump would dump everything.
if [ $# -gt 0 ]; then
  pg_dump "$DATABASE_URL" --schema-only "$@" > /tmp/dump
  cat /tmp/dump
fi
# Our additions to Supabase's own tables, which the schema dump leaves out.
psql "$DATABASE_URL" -XAtq -v ON_ERROR_STOP=1 -c "
  select pg_get_triggerdef(t.oid) || ';'
  from pg_trigger t
  join pg_class c on c.oid = t.tgrelid join pg_namespace n on n.oid = c.relnamespace
  join pg_proc p on p.oid = t.tgfoid join pg_namespace pn on pn.oid = p.pronamespace
  where not tgisinternal and n.nspname in ('auth','storage') and pn.nspname not in ('auth','storage')
  order by 1" -c "
  select format('POLICY %I ON %I.%I %s FOR %s TO %s USING (%s) WITH CHECK (%s);',
    policyname, schemaname, tablename, permissive, cmd, roles, qual, with_check)
  from pg_policies where schemaname in ('auth','storage','realtime') order by 1"
SH
  sed -E 's/[[:space:]]+$//' | grep -vE '^(--|SET |SELECT pg_catalog\.set_config|\\(un)?restrict |$)'
