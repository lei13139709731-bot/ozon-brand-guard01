"""The initial Alembic migration creates and removes the complete schema."""

from pathlib import Path

import pytest
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

from alembic import command
from app.config import get_settings


def test_initial_migration_round_trip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    database_path = tmp_path / "migration.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{database_path}")
    monkeypatch.setenv("APP_ENV", "testing")
    get_settings.cache_clear()

    config = Config("alembic.ini")
    command.upgrade(config, "head")

    engine = create_engine(f"sqlite:///{database_path}")
    table_names = set(inspect(engine).get_table_names())
    assert {
        "products",
        "sellers",
        "seller_snapshots",
        "incidents",
        "evidence",
        "price_rules",
        "audit_logs",
    }.issubset(table_names)
    assert "ix_products_ozon_product_id" in {
        index["name"] for index in inspect(engine).get_indexes("products")
    }
    assert "ix_seller_snapshots_source_reference" in {
        index["name"] for index in inspect(engine).get_indexes("seller_snapshots")
    }
    incident_columns = {column["name"] for column in inspect(engine).get_columns("incidents")}
    assert {
        "risk_factors_json",
        "deduplication_key",
        "occurrence_count",
    }.issubset(incident_columns)
    assert "import_batch_id" in {
        column["name"] for column in inspect(engine).get_columns("seller_snapshots")
    }
    assert "uq_incidents_deduplication_key" in {
        index["name"] for index in inspect(engine).get_indexes("incidents")
    }
    assert "similarity_results" in set(inspect(engine).get_table_names())
    assert "description" in {column["name"] for column in inspect(engine).get_columns("products")}
    assert {
        "ix_similarity_results_product_id",
        "ix_similarity_results_snapshot_id",
        "ix_similarity_results_comparison_type",
    }.issubset({index["name"] for index in inspect(engine).get_indexes("similarity_results")})
    evidence_columns = {column["name"] for column in inspect(engine).get_columns("evidence")}
    assert {
        "seller_snapshot_id",
        "similarity_result_id",
        "mime_type",
        "file_size",
        "updated_at",
    }.issubset(evidence_columns)
    assert {
        "ix_evidence_incident_id",
        "ix_evidence_seller_snapshot_id",
        "ix_evidence_similarity_result_id",
    }.issubset({index["name"] for index in inspect(engine).get_indexes("evidence")})
    assert "incident_reviews" in set(inspect(engine).get_table_names())
    assert {
        "version",
        "investigating_at",
        "ignored_at",
        "resolved_at",
        "reopened_at",
    }.issubset({column["name"] for column in inspect(engine).get_columns("incidents")})
    assert "artifact_key" in {column["name"] for column in inspect(engine).get_columns("evidence")}
    assert "uq_evidence_incident_type_artifact_key" in {
        index["name"] for index in inspect(engine).get_indexes("evidence")
    }
    assert {
        "ix_incident_reviews_incident_id",
        "ix_incident_reviews_incident_created",
        "uq_incident_reviews_incident_idempotency",
    }.issubset({index["name"] for index in inspect(engine).get_indexes("incident_reviews")})
    assert "ozon_sync_runs" in set(inspect(engine).get_table_names())
    assert {
        "sync_type",
        "status",
        "dry_run",
        "network_mode",
        "endpoint_name",
        "endpoint_version",
        "endpoint_verified",
        "started_at",
        "finished_at",
        "pages_processed",
        "records_received",
        "records_created",
        "records_updated",
        "records_skipped",
        "records_failed",
        "error_summary_json",
        "checkpoint_json",
        "request_id",
        "triggered_by",
        "idempotency_key",
        "request_fingerprint",
        "active_lock_key",
        "created_at",
        "updated_at",
    }.issubset({column["name"] for column in inspect(engine).get_columns("ozon_sync_runs")})
    assert {
        "ix_ozon_sync_runs_type_created",
        "ix_ozon_sync_runs_status",
        "uq_ozon_sync_runs_type_idempotency",
        "uq_ozon_sync_runs_active_lock",
    }.issubset({index["name"] for index in inspect(engine).get_indexes("ozon_sync_runs")})
    assert "product_costs" in set(inspect(engine).get_table_names())
    assert {"target_price", "version"}.issubset(
        {column["name"] for column in inspect(engine).get_columns("price_rules")}
    )
    assert {
        "price_rule_id",
        "minimum_price",
        "calculation_json",
        "idempotency_key",
        "request_id",
        "request_fingerprint",
        "active_lock_key",
    }.issubset({column["name"] for column in inspect(engine).get_columns("price_changes")})
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO products "
                "(id, offer_id, sku, name, current_price, currency, stock, is_active, "
                "monitoring_enabled, repricing_enabled, created_at, updated_at) "
                "VALUES (9001, 'migration-offer', 'migration-sku', 'Migration product', "
                "100, 'RUB', 0, 1, 0, 1, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO price_changes "
                "(id, product_id, old_price, proposed_price, calculation_json, reason, "
                "dry_run, status, created_at) "
                "VALUES (9001, 9001, 100, -1, '{}', 'negative circuit test', "
                "1, 'circuit_breaker', CURRENT_TIMESTAMP)"
            )
        )
    command.downgrade(config, "e71f0c2d9a84")
    assert "product_costs" not in set(inspect(engine).get_table_names())
    with engine.connect() as connection:
        downgraded = connection.execute(
            text("SELECT proposed_price, status FROM price_changes WHERE id = 9001")
        ).one()
        assert downgraded.proposed_price == 0
        assert downgraded.status == "failed"
    command.upgrade(config, "head")

    command.downgrade(config, "d0f6a4c8b321")
    assert "ozon_sync_runs" not in set(inspect(engine).get_table_names())
    command.upgrade(config, "head")

    command.downgrade(config, "a92c4d7e510f")
    assert "incident_reviews" not in set(inspect(engine).get_table_names())
    assert "version" not in {column["name"] for column in inspect(engine).get_columns("incidents")}
    command.upgrade(config, "head")

    command.downgrade(config, "f47d13c8a902")
    assert "file_size" not in {column["name"] for column in inspect(engine).get_columns("evidence")}
    assert "similarity_results" in set(inspect(engine).get_table_names())
    command.upgrade(config, "head")

    command.downgrade(config, "b36a7f2c910e")
    assert "similarity_results" not in set(inspect(engine).get_table_names())
    assert "description" not in {
        column["name"] for column in inspect(engine).get_columns("products")
    }
    command.upgrade(config, "head")

    command.downgrade(config, "855f88866511")
    assert "risk_factors_json" not in {
        column["name"] for column in inspect(engine).get_columns("incidents")
    }
    assert "import_batch_id" not in {
        column["name"] for column in inspect(engine).get_columns("seller_snapshots")
    }
    command.upgrade(config, "head")

    command.downgrade(config, "c16083f6a1de")
    assert "ix_products_ozon_product_id" not in {
        index["name"] for index in inspect(engine).get_indexes("products")
    }
    command.upgrade(config, "head")

    command.downgrade(config, "base")
    assert set(inspect(engine).get_table_names()) == {"alembic_version"}
    engine.dispose()
    get_settings.cache_clear()
