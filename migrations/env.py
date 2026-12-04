"""Ambiente Alembic compartilhado entre o CLI e a inicialização da aplicação."""
from alembic import context

from database import create_db_engine, database_path
from models import Base

config = context.config


def run(connection):
    context.configure(connection=connection, target_metadata=Base.metadata,
                      render_as_batch=True, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    raise RuntimeError('Execute as migrações com conexão ao banco para validar a estrutura existente.')
elif config.attributes.get('connection') is not None:
    run(config.attributes['connection'])
else:
    engine = create_db_engine(database_path())
    try:
        with engine.connect().execution_options(sqlite_immediate=True) as connection:
            with connection.begin():
                run(connection)
    finally:
        engine.dispose()
