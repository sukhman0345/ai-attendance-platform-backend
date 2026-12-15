"""table change tracking

Revision ID: 9add40a97fe0
Revises: 123caad1640f
Create Date: 2026-12-14 16:54:21.754505

"""
from typing import Sequence, Union

from alembic import op

from app.db.change_tracking import install_statements, uninstall_statements


# revision identifiers, used by Alembic.
revision: str = '9add40a97fe0'
down_revision: Union[str, Sequence[str], None] = '123caad1640f'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Per-table change counters maintained by triggers (used by the SQL repository's cache)."""
    for statement in install_statements():
        op.execute(statement)


def downgrade() -> None:
    for statement in uninstall_statements():
        op.execute(statement)
