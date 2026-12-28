"""fix signup trigger status

Revision ID: 8c376cdf45cd
Revises: 0001
Create Date: 2026-12-29 03:39:32.504873

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '8c376cdf45cd'
down_revision: Union[str, Sequence[str], None] = '0001'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:

    # The table auth.users and domain.users have an one on one mapping. This ensures that the entry created at auth.users has an equivalent entry in domain.users 
    
    op.execute("""
CREATE OR REPLACE FUNCTION domain.handle_new_user() RETURNS trigger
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
$$
    """)


def downgrade() -> None:
    # The previous version made every signup fail, so it is not restored.
    pass