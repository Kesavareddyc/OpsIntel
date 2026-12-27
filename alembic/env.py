"""Migrations use the same local database ownership/path/transaction rules."""
from alembic import context
from app.config import DatabaseTarget
from app.persistence.database import _engine, process_lock
from app.persistence.schema import metadata
from app.persistence.types import UTCDateTime, FiniteFloat, ExactInteger, JSONObject

config = context.config


def render_item(type_, obj, autogen_context):
    # Freeze storage types in generated migration; do not import runtime model
    # definitions (future type/metadata changes must not rewrite migration 1).
    if type_ == "type":
        if isinstance(obj, UTCDateTime):
            return "sa.DateTime()"
        if isinstance(obj, FiniteFloat):
            return "sa.Float()"
        if isinstance(obj, ExactInteger):
            return "sa.BigInteger()"
        if isinstance(obj, JSONObject):
            return "sa.JSON(none_as_null=True)"
    return False


if context.is_offline_mode():
    raise RuntimeError("use verified online local SQLite migration, not unguarded SQL export")

target = config.attributes.get("opsintel_target") or DatabaseTarget.local()
if not isinstance(target, DatabaseTarget):
    raise ValueError("invalid database target")
with process_lock(target):
    engine = _engine(target)
    try:
        with engine.connect() as connection:
            context.configure(connection=connection, target_metadata=metadata,
                              transactional_ddl=True, render_item=render_item, compare_type=True)
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()
