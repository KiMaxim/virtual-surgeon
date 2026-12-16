from datetime import datetime

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect, text

from virtual_surgeon.bootstrap import build_repositories
from virtual_surgeon.infrastructure.persistence.database import BASELINE_REVISION, MIGRATIONS_DIR, migrate
from virtual_surgeon.infrastructure.persistence.orm import Base


def test_migrations_create_exactly_the_orm_schema(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'fresh.db'}")
    migrate(engine)
    with engine.connect() as conn:
        diffs = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert diffs == []


def test_database_from_before_migrations_is_stamped_and_keeps_its_data(tmp_path):
    url = f"sqlite:///{tmp_path / 'legacy.db'}"
    legacy = create_engine(url)
    _create_pre_alembic_schema(legacy)
    with legacy.begin() as conn:
        conn.execute(text("INSERT INTO patients (id, operated_side, created_at) VALUES (1, 'right', :t)"), {"t": datetime(2026, 12, 1)})

    repos = build_repositories(url, tmp_path / "photos")

    assert repos.patients.get_or_create().operated_side == "right"
    assert "alembic_version" in inspect(create_engine(url)).get_table_names()


def test_legacy_chat_messages_gain_the_observation_link(tmp_path):
    url = f"sqlite:///{tmp_path / 'legacy2.db'}"
    _create_pre_alembic_schema(create_engine(url))
    build_repositories(url, tmp_path / "photos")
    columns = {c["name"] for c in inspect(create_engine(url)).get_columns("chat_messages")}
    assert "observation_id" in columns
    assert {"photos", "observations"} <= set(inspect(create_engine(url)).get_table_names())


def test_migrating_twice_is_harmless(tmp_path):
    url = f"sqlite:///{tmp_path / 'twice.db'}"
    first = build_repositories(url, tmp_path / "photos")
    pid = first.patients.get_or_create().id
    first.measurements.add(pid, "operated", "right", 157.0, 180.0)
    second = build_repositories(url, tmp_path / "photos")
    assert [m.angle_deg for m in second.measurements.history(pid)] == [157.0]


def _create_pre_alembic_schema(engine) -> None:
    """The schema as the app created it before Alembic (= baseline), without the version table."""
    with engine.begin() as conn:
        config = Config()
        config.set_main_option("script_location", str(MIGRATIONS_DIR))
        config.attributes["connection"] = conn
        command.upgrade(config, BASELINE_REVISION)
        conn.exec_driver_sql("DROP TABLE alembic_version")


def test_0010_drops_the_limb_columns_and_keeps_readings_and_details(tmp_path):
    """0009 briefly allowed any limb; 0010 goes back to the forearm case only (user decision 2026-12-15)."""
    url = f"sqlite:///{tmp_path / 'at0009.db'}"
    engine = create_engine(url)
    with engine.begin() as conn:
        config = Config()
        config.set_main_option("script_location", str(MIGRATIONS_DIR))
        config.attributes["connection"] = conn
        command.upgrade(config, "0009_limbs_details_report_facts")
        conn.execute(text("INSERT INTO patients (id, operated_side, operated_limb, created_at) VALUES (1, 'left', 'forearm', :t)"),
                     {"t": datetime(2026, 12, 1)})
        conn.execute(text("INSERT INTO patient_profiles (patient_id, condition_id, history_md, updated_at, full_name, country, activity) "
                          "VALUES (1, 'forearm-orif', '', :t, 'Alex', '', 'judo')"), {"t": datetime(2026, 12, 1)})
        conn.execute(text("INSERT INTO elbow_measurements (patient_id, arm, side, measured_at, angle_deg, target_deg, "
                          "deficit_deg, source, joint) VALUES (1, 'operated', 'left', :t, 160, 180, 20, 'cv_observed', 'elbow')"),
                     {"t": datetime(2026, 12, 1)})

    repos = build_repositories(url, tmp_path / "photos")

    assert "operated_limb" not in {c["name"] for c in inspect(engine).get_columns("patients")}
    assert "joint" not in {c["name"] for c in inspect(engine).get_columns("elbow_measurements")}
    assert repos.patients.get_or_create().operated_side == "left"
    assert [m.deficit_deg for m in repos.measurements.history(1)] == [20.0]
    assert repos.profiles.get(1).details.full_name == "Alex"
