"""Add columns that models have and an existing database does not.

create_all creates missing tables and leaves old tables unchanged, which is why
Render's SQLite file still has a users table without extra_roles.
"""
from sqlalchemy import inspect, text

from app.db.database import Base


def add_missing_columns(sync_conn) -> None:
    inspector = inspect(sync_conn)
    existing = set(inspector.get_table_names())
    quote = sync_conn.dialect.identifier_preparer.quote
    for table in Base.metadata.sorted_tables:
        if table.name not in existing:
            continue
        present = {column["name"] for column in inspector.get_columns(table.name)}
        for column in table.columns:
            if column.name in present or column.primary_key:
                continue
            column_type = column.type.compile(dialect=sync_conn.dialect)
            sync_conn.execute(
                text(f"ALTER TABLE {quote(table.name)} ADD COLUMN {quote(column.name)} {column_type}")
            )
