"""post_creator role and media order

Revision ID: b41d7c92e5a0
Revises: 8c376cdf45cd
Create Date: 2026-12-30

"""

from typing import Sequence, Union

from alembic import op

revision: str = "b41d7c92e5a0"
down_revision: Union[str, Sequence[str], None] = "8c376cdf45cd"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CONSTRAINT = "post_media_post_id_display_order_key"


def upgrade() -> None:
    # Also gives post_media an index on post_id, which it did not have.
    op.create_unique_constraint(
        CONSTRAINT, "post_media", ["post_id", "display_order"], schema="domain"
    )

    # The post_creator service connects as this role. It has no password here, so it cannot
    # log in until one is set by hand: see database/README.md.
    op.execute("CREATE ROLE post_creator LOGIN")
    op.execute("ALTER ROLE post_creator SET statement_timeout = '5s'")
    op.execute("GRANT USAGE ON SCHEMA domain TO post_creator")
    op.execute("GRANT SELECT ON domain.users TO post_creator")
    op.execute("GRANT SELECT, INSERT ON domain.posts, domain.post_media TO post_creator")

    # Row level security is on, so a grant alone would show no rows. The service itself
    # checks which user is asking.
    for table in ("users", "posts", "post_media"):
        op.execute(
            f"CREATE POLICY post_creator_select ON domain.{table}"
            " FOR SELECT TO post_creator USING (true)"
        )
    for table in ("posts", "post_media"):
        op.execute(
            f"CREATE POLICY post_creator_insert ON domain.{table}"
            " FOR INSERT TO post_creator WITH CHECK (true)"
        )


def downgrade() -> None:
    for table in ("posts", "post_media"):
        op.execute(f"DROP POLICY post_creator_insert ON domain.{table}")
    for table in ("users", "posts", "post_media"):
        op.execute(f"DROP POLICY post_creator_select ON domain.{table}")
    op.execute("REVOKE ALL ON domain.users, domain.posts, domain.post_media FROM post_creator")
    op.execute("REVOKE ALL ON SCHEMA domain FROM post_creator")
    op.execute("DROP ROLE post_creator")
    op.drop_constraint(CONSTRAINT, "post_media", schema="domain", type_="unique")
