"""Baseline: the database as built in the Supabase dashboard before Alembic.

The live Supabase database already contains all of this. Mark it as applied there with
`alembic stamp 0001`; only run `alembic upgrade` from scratch on a new, empty project.

Revision ID: 0001
Revises:
Create Date: 2026-12-29

"""

from typing import Sequence, Union

from alembic import op

revision: str = "0001"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA_AND_TYPES = [
    "CREATE SCHEMA domain",
    "CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA extensions",
    "CREATE TYPE domain.user_status AS ENUM ('active', 'deactivated', 'archived', 'deleted')",
    "CREATE TYPE domain.post_status AS ENUM ('active', 'deleted', 'pending', 'rejected')",
    "CREATE TYPE domain.post_user_status AS ENUM ('public', 'private')",
    "CREATE TYPE domain.media_type AS ENUM ('video', 'image', 'audio', 'UNKNOWN')",
    "CREATE TYPE domain.post_media_status AS ENUM ('active', 'rejected', 'pending')",
]

TABLES = [
    """
    CREATE TABLE domain.users (
        id uuid NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now(),
        username varchar NOT NULL,
        status domain.user_status NOT NULL DEFAULT 'active',
        CONSTRAINT users_pkey PRIMARY KEY (id),
        CONSTRAINT users_username_key UNIQUE (username),
        CONSTRAINT users_id_fkey FOREIGN KEY (id) REFERENCES auth.users (id)
    )
    """,
    """
    CREATE TABLE domain.posts (
        created_at timestamptz NOT NULL DEFAULT now(),
        user_id uuid NOT NULL DEFAULT gen_random_uuid(),
        text text NOT NULL,
        long_text text,
        external_link text,
        id uuid NOT NULL DEFAULT gen_random_uuid(),
        parent_post_id uuid,
        post_status domain.post_status NOT NULL,
        post_user_visibility domain.post_user_status NOT NULL,
        messaging_queue_post_id text,
        messaging_queue_name text,
        CONSTRAINT posts_pkey PRIMARY KEY (id),
        CONSTRAINT posts_queue_name_post_id_unique
            UNIQUE (messaging_queue_name, messaging_queue_post_id),
        CONSTRAINT posts_text_length_check
            CHECK (char_length(text) >= 1 AND char_length(text) <= 280),
        CONSTRAINT posts_long_text_length_check
            CHECK (long_text IS NULL OR char_length(long_text) <= 10000),
        CONSTRAINT posts_user_id_fkey FOREIGN KEY (user_id) REFERENCES domain.users (id),
        CONSTRAINT posts_parent_post_id_fkey
            FOREIGN KEY (parent_post_id) REFERENCES domain.posts (id)
    )
    """,
    """
    CREATE TABLE domain.post_media (
        id uuid NOT NULL DEFAULT gen_random_uuid(),
        created_at timestamptz NOT NULL DEFAULT now(),
        post_id uuid NOT NULL DEFAULT gen_random_uuid(),
        media_type domain.media_type NOT NULL DEFAULT 'UNKNOWN',
        storage_path text NOT NULL,
        display_order integer NOT NULL,
        post_media_status domain.post_media_status NOT NULL,
        CONSTRAINT media_pkey PRIMARY KEY (id),
        CONSTRAINT post_media_display_order_check
            CHECK (display_order >= 1 AND display_order <= 4),
        CONSTRAINT media_post_id_fkey FOREIGN KEY (post_id) REFERENCES domain.posts (id)
    )
    """,
    """
    CREATE TABLE domain.post_links (
        id uuid NOT NULL DEFAULT gen_random_uuid(),
        created_at timestamptz NOT NULL DEFAULT now(),
        up_post_id uuid,
        down_post_id uuid,
        weight numeric DEFAULT '1'::numeric,
        count bigint DEFAULT '0'::bigint,
        CONSTRAINT post_links_pkey PRIMARY KEY (id),
        CONSTRAINT unique_up_post_down_post_order UNIQUE (up_post_id, down_post_id),
        CONSTRAINT post_links_up_post_id_fkey
            FOREIGN KEY (up_post_id) REFERENCES domain.posts (id),
        CONSTRAINT post_links_down_post_id_fkey
            FOREIGN KEY (down_post_id) REFERENCES domain.posts (id)
    )
    """,
    """
    CREATE TABLE domain.post_links_users (
        link_id uuid NOT NULL,
        user_id uuid NOT NULL,
        created_at timestamptz NOT NULL DEFAULT timezone('utc'::text, now()),
        CONSTRAINT post_links_users_pkey PRIMARY KEY (link_id, user_id),
        CONSTRAINT post_links_users_link_id_fkey
            FOREIGN KEY (link_id) REFERENCES domain.post_links (id) ON DELETE CASCADE,
        CONSTRAINT post_links_users_user_id_fkey
            FOREIGN KEY (user_id) REFERENCES domain.users (id) ON DELETE CASCADE
    )
    """,
]

COMMENTS = [
    "COMMENT ON TABLE domain.users IS 'direct one to one mapping with auth.users'",
    "COMMENT ON TABLE domain.posts IS 'Posts represent a node in our knowledge graph'",
    "COMMENT ON TABLE domain.post_links IS 'Relations between 2 nodes (aka posts)'",
    """COMMENT ON COLUMN domain.posts.messaging_queue_name
       IS 'name of the messaging queue from with this post was inserted'""",
    """COMMENT ON COLUMN domain.posts.messaging_queue_post_id
       IS 'unique id of post within a messaging queue'""",
]

FUNCTIONS_AND_TRIGGERS = [
    # Copied as they are in the live database, comments included.
    """
CREATE FUNCTION domain.handle_new_user() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'domain'
    AS $$
BEGIN
    INSERT INTO domain.users (
        id,
        username,
        status,
        created_at
    )
    VALUES (
        NEW.id,
        -- Extracts 'username' from metadata if passed at signup; falls back to email prefix or UUID
        COALESCE(
            NEW.raw_user_meta_data->>'username',
            split_part(NEW.email, '@', 1)
        ),
        -- Default status for new users (adjust 'active' to match your enum/check constraint)
        COALESCE(NEW.raw_user_meta_data->>'status', 'active'),
        NEW.created_at
    )
    ON CONFLICT (id) DO NOTHING;

    RETURN NEW;
END;
$$
    """,
    """
CREATE FUNCTION domain.update_post_link_user_count() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'domain', 'pg_temp'
    AS $$
BEGIN
    IF (TG_OP = 'INSERT') THEN
        UPDATE domain.post_links
        SET count = count + 1
        WHERE id = NEW.link_id;
        RETURN NEW;

    ELSIF (TG_OP = 'DELETE') THEN
        UPDATE domain.post_links
        SET count = GREATEST(0, count - 1)
        WHERE id = OLD.link_id;
        RETURN OLD;
    END IF;

    RETURN NULL;
END;
$$
    """,
    """
    CREATE TRIGGER on_auth_user_created
        AFTER INSERT ON auth.users
        FOR EACH ROW EXECUTE FUNCTION domain.handle_new_user()
    """,
    """
    CREATE TRIGGER trigger_update_post_link_user_count
        AFTER INSERT OR DELETE ON domain.post_links_users
        FOR EACH ROW EXECUTE FUNCTION domain.update_post_link_user_count()
    """,
]

ACCESS = [
    "ALTER TABLE domain.users ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE domain.posts ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE domain.post_media ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE domain.post_links ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE domain.post_links_users ENABLE ROW LEVEL SECURITY",
    "GRANT USAGE ON SCHEMA domain TO service_role",
    "GRANT ALL ON TABLE domain.users, domain.posts, domain.post_media TO service_role",
    """CREATE POLICY "service_rol wcg0p1_0" ON storage.objects
       FOR INSERT TO service_role WITH CHECK (bucket_id = 'post_media'::text)""",
    """CREATE POLICY "service_rol wcg0p1_1" ON storage.objects
       FOR SELECT TO service_role USING (bucket_id = 'post_media'::text)""",
    """CREATE POLICY "service_rol wcg0p1_2" ON storage.objects
       FOR UPDATE TO service_role USING (bucket_id = 'post_media'::text)""",
    """CREATE POLICY "service_rol wcg0p1_3" ON storage.objects
       FOR DELETE TO service_role USING (bucket_id = 'post_media'::text)""",
]


def upgrade() -> None:
    for statement in (
        *SCHEMA_AND_TYPES,
        *TABLES,
        *COMMENTS,
        *FUNCTIONS_AND_TRIGGERS,
        *ACCESS,
    ):
        op.execute(statement)


def downgrade() -> None:
    # Undoing the baseline would drop every table and all data.
    raise RuntimeError("The baseline cannot be downgraded.")
