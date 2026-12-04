"""Adiciona índices para situação e ordenação cronológica."""
from alembic import op

revision = '0002_indexes'
down_revision = '0001_documents'
branch_labels = None
depends_on = None


def upgrade():
    op.create_index('ix_documents_status', 'documents', ['status'])
    op.create_index('ix_documents_created', 'documents', ['created'])


def downgrade():
    op.drop_index('ix_documents_created', table_name='documents')
    op.drop_index('ix_documents_status', table_name='documents')
