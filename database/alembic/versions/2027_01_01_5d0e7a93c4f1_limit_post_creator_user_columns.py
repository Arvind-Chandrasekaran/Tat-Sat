"""limit post_creator to the id and status of users

Revision ID: 5d0e7a93c4f1
Revises: b410c1aea2b5
Create Date: 2027-01-01

"""

from typing import Sequence, Union

from alembic import op

revision: str = "5d0e7a93c4f1"
down_revision: Union[str, Sequence[str], None] = "b410c1aea2b5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # The table-wide grant must go first: while it exists, column grants limit nothing.
    op.execute("REVOKE SELECT ON domain.users FROM post_creator")
    op.execute("GRANT SELECT (id, status) ON domain.users TO post_creator")


def downgrade() -> None:
    op.execute("REVOKE SELECT (id, status) ON domain.users FROM post_creator")
    op.execute("GRANT SELECT ON domain.users TO post_creator")
