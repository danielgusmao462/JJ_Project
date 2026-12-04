"""Cria a tabela inicial ou reconhece a estrutura legada sem reescrever dados."""
from alembic import op
import sqlalchemy as sa

revision = '0001_documents'
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    inspector = sa.inspect(connection)
    if inspector.has_table('documents'):
        columns = {col['name']: col for col in inspector.get_columns('documents')}
        text_names = {'id', 'sha256', 'filename', 'status', 'fields', 'extraction', 'error', 'created', 'updated'}
        integer_names = {'pages', 'size', 'revision'}
        unique = [c['column_names'] for c in inspector.get_unique_constraints('documents')]
        unique += [i['column_names'] for i in inspector.get_indexes('documents') if i.get('unique')]
        compatible = (
            set(columns) == text_names | integer_names
            and all(isinstance(columns[n]['type'], sa.Text) for n in text_names)
            and all(isinstance(columns[n]['type'], sa.Integer) for n in integer_names)
            and inspector.get_pk_constraint('documents')['constrained_columns'] == ['id']
            and ['sha256'] in unique
            and all(not columns[n]['nullable'] for n in (text_names | integer_names) - {'id', 'extraction', 'error'})
        )
        if not compatible:
            raise RuntimeError('Estrutura de documents desconhecida. Migração interrompida para preservar os dados.')
        return
    op.create_table(
        'documents',
        sa.Column('id', sa.Text(), primary_key=True, nullable=True),
        sa.Column('sha256', sa.Text(), nullable=False, unique=True),
        sa.Column('filename', sa.Text(), nullable=False),
        sa.Column('pages', sa.Integer(), nullable=False),
        sa.Column('size', sa.Integer(), nullable=False),
        sa.Column('status', sa.Text(), nullable=False),
        sa.Column('fields', sa.Text(), nullable=False),
        sa.Column('extraction', sa.Text(), nullable=True),
        sa.Column('error', sa.Text(), nullable=True),
        sa.Column('revision', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('created', sa.Text(), nullable=False),
        sa.Column('updated', sa.Text(), nullable=False),
    )


def downgrade():
    # A migração inicial nunca deve apagar um acervo por acidente.
    raise RuntimeError('A remoção da tabela documents não é suportada. Restaure um backup se necessário.')
