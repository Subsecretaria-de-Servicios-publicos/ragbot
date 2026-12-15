"""chat_login

Chat privado: usuarios propios de cada bot (chat_users), chatbots.require_login y
conversations.chat_user_id para saber quién escribió cada conversación.

Revision ID: 0021_chat_login
Revises: 0020_sovra_holder_did
Create Date: 2026-12-16 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = '0021_chat_login'
down_revision: Union[str, None] = '0020_sovra_holder_did'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('chatbots', sa.Column('require_login', sa.Boolean(), nullable=False, server_default=sa.false()))
    op.create_table(
        'chat_users',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('chatbot_id', sa.String(36), sa.ForeignKey('chatbots.id', ondelete='CASCADE'), nullable=False),
        sa.Column('username', sa.String(100), nullable=False),
        sa.Column('full_name', sa.String(200), nullable=True),
        sa.Column('email', sa.String(255), nullable=True),
        sa.Column('password_hash', sa.String(255), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('failed_attempts', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('locked_until', sa.DateTime(timezone=True), nullable=True),
        sa.Column('last_login_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint('chatbot_id', 'username', name='uq_chat_user_bot_username'),
    )
    op.add_column('conversations', sa.Column('chat_user_id', sa.String(36), nullable=True))
    op.create_foreign_key('fk_conversations_chat_user', 'conversations', 'chat_users',
                          ['chat_user_id'], ['id'], ondelete='SET NULL')


def downgrade() -> None:
    op.drop_constraint('fk_conversations_chat_user', 'conversations', type_='foreignkey')
    op.drop_column('conversations', 'chat_user_id')
    op.drop_table('chat_users')
    op.drop_column('chatbots', 'require_login')
