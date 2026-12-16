"""chat history

Revision ID: e83b5f1c9d47
Revises: c41d7be0a925
Create Date: 2026-12-16 12:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e83b5f1c9d47'
down_revision: Union[str, Sequence[str], None] = 'c41d7be0a925'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

NEW_TABLES = ("chat_sessions", "chat_messages")


def upgrade() -> None:
    op.create_table('chat_sessions',
    sa.Column('session_id', sa.String(length=32), nullable=False),
    sa.Column('user_id', sa.String(length=40), nullable=False),
    sa.Column('role', sa.String(length=10), nullable=False),
    sa.Column('title', sa.String(length=120), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('summary', sa.Text(), nullable=True),
    sa.Column('summarized', sa.Integer(), nullable=False),
    sa.Column('actions', sa.Text(), nullable=False),
    sa.PrimaryKeyConstraint('session_id', name=op.f('pk_chat_sessions'))
    )
    op.create_index('ix_chat_sessions_user', 'chat_sessions', ['user_id', 'role'], unique=False)
    op.create_table('chat_messages',
    sa.Column('message_id', sa.String(length=40), nullable=False),
    sa.Column('session_id', sa.String(length=32), nullable=False),
    sa.Column('position', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('content', sa.Text(), nullable=False),
    sa.ForeignKeyConstraint(['session_id'], ['chat_sessions.session_id'], name=op.f('fk_chat_messages_session_id_chat_sessions')),
    sa.PrimaryKeyConstraint('message_id', name=op.f('pk_chat_messages'))
    )
    op.create_index(op.f('ix_chat_messages_session_id'), 'chat_messages', ['session_id'], unique=False)

    # Change counters, as for every table (see app/db/change_tracking.py).
    for table in NEW_TABLES:
        op.execute(f"INSERT INTO table_versions (table_name, version) VALUES ('{table}', 1) ON CONFLICT DO NOTHING")
        op.execute(f"CREATE TRIGGER trg_{table}_version AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON {table} "
                   "FOR EACH STATEMENT EXECUTE FUNCTION bump_table_version()")


def downgrade() -> None:
    for table in reversed(NEW_TABLES):
        op.execute(f"DELETE FROM table_versions WHERE table_name = '{table}'")
        op.drop_table(table)
