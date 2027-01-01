CREATE SCHEMA domain;
ALTER SCHEMA domain OWNER TO postgres;
CREATE TYPE domain.media_type AS ENUM (
    'video',
    'image',
    'audio',
    'UNKNOWN'
);
ALTER TYPE domain.media_type OWNER TO postgres;
CREATE TYPE domain.post_media_status AS ENUM (
    'active',
    'rejected',
    'pending',
    'deleted'
);
ALTER TYPE domain.post_media_status OWNER TO postgres;
CREATE TYPE domain.post_status AS ENUM (
    'active',
    'deleted',
    'pending',
    'rejected'
);
ALTER TYPE domain.post_status OWNER TO postgres;
CREATE TYPE domain.post_user_status AS ENUM (
    'public',
    'private'
);
ALTER TYPE domain.post_user_status OWNER TO postgres;
CREATE TYPE domain.user_status AS ENUM (
    'active',
    'deactivated',
    'archived',
    'deleted'
);
ALTER TYPE domain.user_status OWNER TO postgres;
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
        -- Use the username sent at signup, or the part of the email before the @
        COALESCE(
            NEW.raw_user_meta_data->>'username',
            split_part(NEW.email, '@', 1)
        ),
        -- Always active: users must not choose their own status
        'active'::domain.user_status,
        NEW.created_at
    )
    ON CONFLICT (id) DO NOTHING;
    RETURN NEW;
END;
$$;
ALTER FUNCTION domain.handle_new_user() OWNER TO postgres;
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
$$;
ALTER FUNCTION domain.update_post_link_user_count() OWNER TO postgres;
CREATE TABLE domain.post_links (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    up_post_id uuid,
    down_post_id uuid,
    weight numeric DEFAULT '1'::numeric,
    count bigint DEFAULT '0'::bigint
);
ALTER TABLE domain.post_links OWNER TO postgres;
COMMENT ON TABLE domain.post_links IS 'Relations between 2 nodes (aka posts)';
CREATE TABLE domain.post_links_users (
    link_id uuid NOT NULL,
    user_id uuid NOT NULL,
    created_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL
);
ALTER TABLE domain.post_links_users OWNER TO postgres;
CREATE TABLE domain.post_media (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    post_id uuid DEFAULT gen_random_uuid() NOT NULL,
    media_type domain.media_type DEFAULT 'UNKNOWN'::domain.media_type NOT NULL,
    storage_path text NOT NULL,
    display_order integer NOT NULL,
    post_media_status domain.post_media_status NOT NULL,
    CONSTRAINT post_media_display_order_check CHECK (((display_order >= 1) AND (display_order <= 4)))
);
ALTER TABLE domain.post_media OWNER TO postgres;
CREATE TABLE domain.posts (
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    user_id uuid DEFAULT gen_random_uuid() NOT NULL,
    text text NOT NULL,
    long_text text,
    external_link text,
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    parent_post_id uuid,
    post_status domain.post_status NOT NULL,
    post_user_visibility domain.post_user_status NOT NULL,
    messaging_queue_post_id text,
    messaging_queue_name text,
    CONSTRAINT posts_long_text_length_check CHECK (((long_text IS NULL) OR (char_length(long_text) <= 10000))),
    CONSTRAINT posts_text_length_check CHECK (((char_length(text) >= 1) AND (char_length(text) <= 280)))
);
ALTER TABLE domain.posts OWNER TO postgres;
COMMENT ON TABLE domain.posts IS 'Posts represent a node in our knowledge graph';
COMMENT ON COLUMN domain.posts.messaging_queue_post_id IS 'unique id of post within a messaging queue';
COMMENT ON COLUMN domain.posts.messaging_queue_name IS 'name of the messaging queue from with this post was inserted';
CREATE TABLE domain.users (
    id uuid NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    username character varying NOT NULL,
    status domain.user_status DEFAULT 'active'::domain.user_status NOT NULL
);
ALTER TABLE domain.users OWNER TO postgres;
COMMENT ON TABLE domain.users IS 'direct one to one mapping with auth.users';
ALTER TABLE ONLY domain.post_media
    ADD CONSTRAINT media_pkey PRIMARY KEY (id);
ALTER TABLE ONLY domain.post_links
    ADD CONSTRAINT post_links_pkey PRIMARY KEY (id);
ALTER TABLE ONLY domain.post_links_users
    ADD CONSTRAINT post_links_users_pkey PRIMARY KEY (link_id, user_id);
ALTER TABLE ONLY domain.post_media
    ADD CONSTRAINT post_media_post_id_display_order_key UNIQUE (post_id, display_order);
ALTER TABLE ONLY domain.posts
    ADD CONSTRAINT posts_pkey PRIMARY KEY (id);
ALTER TABLE ONLY domain.posts
    ADD CONSTRAINT posts_queue_name_post_id_unique UNIQUE (messaging_queue_name, messaging_queue_post_id);
ALTER TABLE ONLY domain.post_links
    ADD CONSTRAINT unique_up_post_down_post_order UNIQUE (up_post_id, down_post_id);
ALTER TABLE ONLY domain.users
    ADD CONSTRAINT users_pkey PRIMARY KEY (id);
ALTER TABLE ONLY domain.users
    ADD CONSTRAINT users_username_key UNIQUE (username);
CREATE TRIGGER trigger_update_post_link_user_count AFTER INSERT OR DELETE ON domain.post_links_users FOR EACH ROW EXECUTE FUNCTION domain.update_post_link_user_count();
ALTER TABLE ONLY domain.post_media
    ADD CONSTRAINT media_post_id_fkey FOREIGN KEY (post_id) REFERENCES domain.posts(id);
ALTER TABLE ONLY domain.post_links
    ADD CONSTRAINT post_links_down_post_id_fkey FOREIGN KEY (down_post_id) REFERENCES domain.posts(id);
ALTER TABLE ONLY domain.post_links
    ADD CONSTRAINT post_links_up_post_id_fkey FOREIGN KEY (up_post_id) REFERENCES domain.posts(id);
ALTER TABLE ONLY domain.post_links_users
    ADD CONSTRAINT post_links_users_link_id_fkey FOREIGN KEY (link_id) REFERENCES domain.post_links(id) ON DELETE CASCADE;
ALTER TABLE ONLY domain.post_links_users
    ADD CONSTRAINT post_links_users_user_id_fkey FOREIGN KEY (user_id) REFERENCES domain.users(id) ON DELETE CASCADE;
ALTER TABLE ONLY domain.posts
    ADD CONSTRAINT posts_parent_post_id_fkey FOREIGN KEY (parent_post_id) REFERENCES domain.posts(id);
ALTER TABLE ONLY domain.posts
    ADD CONSTRAINT posts_user_id_fkey FOREIGN KEY (user_id) REFERENCES domain.users(id);
ALTER TABLE ONLY domain.users
    ADD CONSTRAINT users_id_fkey FOREIGN KEY (id) REFERENCES auth.users(id);
CREATE POLICY post_creator_insert ON domain.post_media FOR INSERT TO post_creator WITH CHECK (true);
CREATE POLICY post_creator_insert ON domain.posts FOR INSERT TO post_creator WITH CHECK (true);
CREATE POLICY post_creator_select ON domain.post_media FOR SELECT TO post_creator USING (true);
CREATE POLICY post_creator_select ON domain.posts FOR SELECT TO post_creator USING (true);
CREATE POLICY post_creator_select ON domain.users FOR SELECT TO post_creator USING (true);
ALTER TABLE domain.post_links ENABLE ROW LEVEL SECURITY;
ALTER TABLE domain.post_links_users ENABLE ROW LEVEL SECURITY;
ALTER TABLE domain.post_media ENABLE ROW LEVEL SECURITY;
ALTER TABLE domain.posts ENABLE ROW LEVEL SECURITY;
ALTER TABLE domain.users ENABLE ROW LEVEL SECURITY;
GRANT USAGE ON SCHEMA domain TO service_role;
GRANT USAGE ON SCHEMA domain TO post_creator;
GRANT ALL ON TABLE domain.post_media TO service_role;
GRANT SELECT,INSERT ON TABLE domain.post_media TO post_creator;
GRANT ALL ON TABLE domain.posts TO service_role;
GRANT SELECT,INSERT ON TABLE domain.posts TO post_creator;
GRANT ALL ON TABLE domain.users TO service_role;
GRANT SELECT(id) ON TABLE domain.users TO post_creator;
GRANT SELECT(status) ON TABLE domain.users TO post_creator;
CREATE TRIGGER on_auth_user_created AFTER INSERT ON auth.users FOR EACH ROW EXECUTE FUNCTION domain.handle_new_user();
POLICY "service_rol wcg0p1_0" ON storage.objects PERMISSIVE FOR INSERT TO {service_role} USING () WITH CHECK ((bucket_id = 'post_media'::text));
POLICY "service_rol wcg0p1_1" ON storage.objects PERMISSIVE FOR SELECT TO {service_role} USING ((bucket_id = 'post_media'::text)) WITH CHECK ();
POLICY "service_rol wcg0p1_2" ON storage.objects PERMISSIVE FOR UPDATE TO {service_role} USING ((bucket_id = 'post_media'::text)) WITH CHECK ();
POLICY "service_rol wcg0p1_3" ON storage.objects PERMISSIVE FOR DELETE TO {service_role} USING ((bucket_id = 'post_media'::text)) WITH CHECK ();
