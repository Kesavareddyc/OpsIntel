"""Explicit migration entry point; no implicit schema creation on startup."""
from alembic import command
from alembic.config import Config
from app.config import PROJECT_ROOT, DatabaseTarget


def migration_config(target: DatabaseTarget) -> Config:
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.attributes["opsintel_target"] = target
    return config


def upgrade_head(target: DatabaseTarget) -> None:
    command.upgrade(migration_config(target), "head")


if __name__ == "__main__":
    upgrade_head(DatabaseTarget.local())
