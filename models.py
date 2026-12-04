"""Mapeamento ORM; a estrutura física é versionada nas migrações Alembic."""
import json

from sqlalchemy import Index, Integer, Text, TypeDecorator
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class JSONText(TypeDecorator):
    """JSON em TEXT para manter compatibilidade com os registros já existentes."""
    impl = Text
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return json.dumps(value, ensure_ascii=False) if value is not None else None

    def process_result_value(self, value, dialect):
        return json.loads(value) if value is not None else None


class Base(DeclarativeBase):
    pass


class Document(Base):
    __tablename__ = 'documents'
    __table_args__ = (
        Index('ix_documents_status', 'status'),
        Index('ix_documents_created', 'created'),
    )

    # O SQLite legado declara TEXT PRIMARY KEY sem NOT NULL explícito.
    id: Mapped[str] = mapped_column(Text, primary_key=True, nullable=True)
    sha256: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    filename: Mapped[str] = mapped_column(Text, nullable=False)
    pages: Mapped[int] = mapped_column(Integer, nullable=False)
    size: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    fields: Mapped[dict] = mapped_column(JSONText, nullable=False)
    extraction: Mapped[dict | None] = mapped_column(JSONText, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, server_default='0')
    created: Mapped[str] = mapped_column(Text, nullable=False)
    updated: Mapped[str] = mapped_column(Text, nullable=False)

    def to_dict(self):
        return {column.key: getattr(self, column.key) for column in self.__table__.columns}
