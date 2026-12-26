"""Alembic migrations, run for real against a throwaway SQLite file"""
from pathlib import Path

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, text

from app.database import Base
from app.models.agent import Agent
from app.models.property import Property

BACKEND = Path(__file__).resolve().parents[2]


@pytest.fixture
def config():
    return Config(str(BACKEND / "alembic.ini"))


@pytest.fixture
def db(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'migrations.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    engine = create_engine(url)
    yield engine
    engine.dispose()


def stamped(engine):
    with engine.connect() as conn:
        return conn.execute(text("SELECT version_num FROM alembic_version")).scalars().all()


def schema_drift(engine):
    with engine.connect() as conn:
        return compare_metadata(MigrationContext.configure(conn), Base.metadata)


def stamp(engine, revision):
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL PRIMARY KEY)"))
        conn.execute(text("INSERT INTO alembic_version VALUES (:v)"), {"v": revision})


def add_agent(engine, agent_id="a1"):
    with engine.begin() as conn:
        conn.execute(Agent.__table__.insert().values(
            id=agent_id, full_name="Dana", email="dana@example.com", password_hash="x"))
        conn.execute(Property.__table__.insert().values(
            id="p1", agent_id=agent_id, city="Haifa", address="Herzl 1", price=1))


def row_counts(engine):
    with engine.connect() as conn:
        return tuple(conn.execute(text(f"SELECT COUNT(*) FROM {t}")).scalar()
                     for t in ("agents", "properties"))


def test_history_loads_outside_a_migration_run(config):
    assert len(ScriptDirectory.from_config(config).get_heads()) == 1
    command.history(config)


def test_empty_database_gets_the_model_schema(config, db):
    command.upgrade(config, "head")

    assert {"agents", "properties"} <= set(inspect(db).get_table_names())
    assert schema_drift(db) == []
    fk = inspect(db).get_foreign_keys("properties")[0]
    assert fk["options"].get("ondelete") == "CASCADE"


def test_database_built_by_create_all_is_adopted_with_its_data(config, db):
    Base.metadata.create_all(bind=db)
    add_agent(db)

    command.upgrade(config, "head")
    command.upgrade(config, "head")  # every boot runs it again

    assert row_counts(db) == (1, 1)
    assert stamped(db) == ["0001_baseline"]


def test_partial_database_gets_only_the_missing_table(config, db):
    Agent.__table__.create(bind=db)

    command.upgrade(config, "head")

    assert schema_drift(db) == []


@pytest.mark.parametrize("legacy", [
    "a5bef098f600", "9c25328f322f", "7d4d841390d0", "182943008eff", "8f845225fe88", "920e0c32223f",
    "2db85e850516", "5c77b55a6977", "70d99f1184ce", "25cdedf5ece8", "00f9cf82b86c", "3c9da2dfd1f0",
    "80a228ee1e7c", "548380a83b5f", "d16598e2c455",
])
def test_database_stamped_by_the_old_chain_is_adopted(config, db, legacy):
    Base.metadata.create_all(bind=db)
    add_agent(db)
    stamp(db, legacy)

    command.upgrade(config, "head")

    assert row_counts(db) == (1, 1)
    assert stamped(db) == ["0001_baseline"]


def test_reading_the_version_does_not_remove_an_old_stamp(config, db):
    stamp(db, "d16598e2c455")

    with pytest.raises(Exception, match="d16598e2c455"):
        command.current(config)

    assert stamped(db) == ["d16598e2c455"]


def test_existing_table_with_missing_columns_stops_the_upgrade(config, db):
    with db.begin() as conn:
        conn.execute(text("CREATE TABLE properties (id VARCHAR(36) PRIMARY KEY, city VARCHAR(100))"))

    with pytest.raises(RuntimeError, match="properties.price"):
        command.upgrade(config, "head")

    assert "agents" not in inspect(db).get_table_names()


def test_autogenerate_keeps_tables_of_deleted_models(config, db):
    command.upgrade(config, "head")
    with db.begin() as conn:
        conn.execute(text("CREATE TABLE conversations (id INTEGER)"))

    command.check(config)  # raises if it would emit any change


def test_unknown_revision_stops_the_upgrade(config, db):
    stamp(db, "from_the_future")

    with pytest.raises(Exception, match="from_the_future"):
        command.upgrade(config, "head")

    assert stamped(db) == ["from_the_future"]


def test_downgrade_refuses_to_delete_data(config, db):
    command.upgrade(config, "head")
    add_agent(db)

    with pytest.raises(NotImplementedError):
        command.downgrade(config, "base")

    assert row_counts(db) == (1, 1)
