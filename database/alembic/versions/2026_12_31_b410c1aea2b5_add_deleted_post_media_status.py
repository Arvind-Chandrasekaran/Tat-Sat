"""add deleted post media status

Revision ID: b410c1aea2b5
Revises: b41d7c92e5a0
Create Date: 2026-12-31

"""

from typing import Sequence, Union

from alembic import op

revision: str = "b410c1aea2b5"
down_revision: Union[str, Sequence[str], None] = "b41d7c92e5a0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TYPE domain.post_media_status ADD VALUE 'deleted'")


def downgrade() -> None:
    # Postgres cannot drop an enum value, so the type is rebuilt without it. If any row is
    # 'deleted', the cast fails and nothing changes: no data is rewritten.
    op.execute("ALTER TYPE domain.post_media_status RENAME TO post_media_status_old")
    op.execute(
        "CREATE TYPE domain.post_media_status AS ENUM ('active', 'rejected', 'pending')"
    )
    op.execute(
        "ALTER TABLE domain.post_media ALTER COLUMN post_media_status"
        " TYPE domain.post_media_status"
        " USING post_media_status::text::domain.post_media_status"
    )
    op.execute("DROP TYPE domain.post_media_status_old")
