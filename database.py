"""Conexões, sessões, migrações e backup do SQLite."""
import json
import os
import sqlite3
import unicodedata
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import URL, create_engine, event, inspect
from sqlalchemy.orm import Session

BASE_DIR = Path(__file__).resolve().parent


def normalized(value):
    return ''.join(c for c in unicodedata.normalize('NFKD', value or '').casefold()
                   if not unicodedata.combining(c))


def search_text(filename, fields):
    values = json.loads(fields)
    return normalized(' '.join([filename] + [v for v in values.values() if v]))


def compact_identifier(value):
    return ''.join(c for c in value or '' if c.isalnum()).casefold()


def database_path():
    return Path(os.getenv('DATA_DIR', str(BASE_DIR / 'data'))) / 'documents.sqlite3'


def create_db_engine(path):
    path = Path(path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(URL.create('sqlite+pysqlite', database=str(path)),
                           connect_args={'timeout': 20, 'check_same_thread': False})

    @event.listens_for(engine, 'connect')
    def configure_connection(connection, _):
        # Controle explícito de BEGIN permite rollback inclusive de DDL no SQLite.
        connection.isolation_level = None
        with_cursor = connection.cursor()
        try:
            with_cursor.execute('PRAGMA journal_mode=WAL')
            with_cursor.execute('PRAGMA foreign_keys=ON')
        finally:
            with_cursor.close()
        connection.create_function('search_text', 2, search_text, deterministic=True)
        connection.create_function('compact_identifier', 1, compact_identifier, deterministic=True)

    @event.listens_for(engine, 'begin')
    def begin(connection):
        immediate = connection.get_execution_options().get('sqlite_immediate', False)
        connection.exec_driver_sql('BEGIN IMMEDIATE' if immediate else 'BEGIN')

    return engine


def migration_config():
    return Config(str(BASE_DIR / 'alembic.ini'))


class Database:
    def __init__(self, path):
        self.path = Path(path).resolve()
        self.engine = create_db_engine(self.path)

    def backup(self):
        directory = self.path.parent / 'backups'
        directory.mkdir(exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
        target = directory / f'documents-before-migration-{stamp}.sqlite3'
        source = sqlite3.connect(self.path)
        destination = sqlite3.connect(target)
        try:
            source.backup(destination)
        finally:
            destination.close()
            source.close()
        return target

    def migrate(self):
        config = migration_config()
        head = ScriptDirectory.from_config(config).get_current_head()
        with self.engine.connect() as connection:
            current = MigrationContext.configure(connection).get_current_revision()
            has_documents = inspect(connection).has_table('documents')
        if current == head:
            return
        if has_documents:
            self.backup()
        with self.engine.connect().execution_options(sqlite_immediate=True) as connection:
            with connection.begin():
                config.attributes['connection'] = connection
                command.upgrade(config, 'head')

    @contextmanager
    def session(self, *, write=False):
        # Cada operação/thread tem sua própria sessão e transação.
        with self.engine.connect().execution_options(sqlite_immediate=write) as connection:
            with connection.begin():
                with Session(bind=connection, expire_on_commit=False,
                             join_transaction_mode='rollback_only') as session:
                    yield session
                    session.flush()

    def close(self):
        self.engine.dispose()
