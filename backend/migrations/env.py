import os
import sys
from logging.config import fileConfig

from sqlalchemy import engine_from_config, inspect, pool, text
from alembic import context


# מוסיף את תיקיית הבסיס ל-PYTHONPATH
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

# טוען משתני סביבה מקובץ .env
from dotenv import load_dotenv
load_dotenv()

# מייבא את Base ואת כל המודלים
from app.database import Base
from app.models import agent, property

# Alembic config object
config = context.config

# מוודא ש-Alembic מקבל את DATABASE_URL מהסביבה
config.set_main_option("sqlalchemy.url", os.getenv("DATABASE_URL", "").replace("%", "%%"))

# הגדרת לוגים אם יש קובץ
if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

# Alembic יסתכל על כל המודלים שלך כאן
target_metadata = Base.metadata


# Revisions of the chain that 0001_baseline replaced. A database still stamped with one of them
# would fail with "Can't locate revision", so the stamp is removed and the baseline adopts it.
LEGACY_REVISIONS = {
    "2db85e850516", "5c77b55a6977", "70d99f1184ce", "25cdedf5ece8", "00f9cf82b86c",
    "3c9da2dfd1f0", "80a228ee1e7c", "548380a83b5f", "d16598e2c455",
}


def forget_legacy_revisions(connection) -> None:
    if not inspect(connection).has_table("alembic_version"):
        return
    stamped = connection.execute(text("SELECT version_num FROM alembic_version")).scalars().all()
    for revision in LEGACY_REVISIONS.intersection(stamped):
        print(f"⚠️ Removing legacy alembic revision stamp: {revision}")
        connection.execute(
            text("DELETE FROM alembic_version WHERE version_num = :v"), {"v": revision})


def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
        )

        with context.begin_transaction():
            forget_legacy_revisions(connection)
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
