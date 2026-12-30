-- The parts of a Supabase project that our migrations expect to exist already.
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

-- Migrations run as `postgres`, which on Supabase is not a superuser.
GRANT USAGE ON SCHEMA extensions TO postgres;
GRANT ALL ON SCHEMA auth, storage TO postgres;
ALTER TABLE auth.users OWNER TO postgres;
ALTER TABLE storage.objects OWNER TO postgres;
