"""Direct branch coverage for phase-two business services."""

from pathlib import Path

import pytest

import app.models  # noqa: F401
from app.database.base import Base
from app.database.session import DatabaseManager
from app.exceptions import ConflictError, NotFoundError, ValidationAppError
from app.providers.manual_import import ManualImportProvider
from app.schemas.product import ProductCreate, ProductUpdate
from app.services.audit_service import AuditContext
from app.services.import_service import ImportService
from app.services.product_service import ProductService

_AUDIT_CONTEXT = AuditContext(actor="test", request_id="request", ip_address="127.0.0.1")


def _product(offer_id: str) -> ProductCreate:
    return ProductCreate(
        offer_id=offer_id,
        sku=f"sku-{offer_id}",
        name=f"Product {offer_id}",
        current_price="100.00",
        minimum_price="80.00",
    )


@pytest.mark.asyncio
async def test_product_service_conflicts_not_found_and_archive(tmp_path: Path) -> None:
    manager = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'products.db'}")
    async with manager.engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    async with manager.session() as session:
        service = ProductService(session)
        first = await service.create(_product("first"), audit_context=_AUDIT_CONTEXT)
        second = await service.create(_product("second"), audit_context=_AUDIT_CONTEXT)

        assert len(await service.list(offset=0, limit=10)) == 2
        assert (await service.get(first.id)).offer_id == "first"
        updated = await service.update(
            first.id,
            ProductUpdate(name="Updated directly"),
            audit_context=_AUDIT_CONTEXT,
        )
        assert updated.name == "Updated directly"
        with pytest.raises(ValidationAppError, match="cannot be null"):
            await service.update(
                first.id,
                ProductUpdate(current_price=None),
                audit_context=_AUDIT_CONTEXT,
            )
        with pytest.raises(ConflictError, match="already exists"):
            await service.create(_product("first"), audit_context=_AUDIT_CONTEXT)
        with pytest.raises(ConflictError, match="already exists"):
            await service.update(
                second.id,
                ProductUpdate(offer_id="first"),
                audit_context=_AUDIT_CONTEXT,
            )
        with pytest.raises(NotFoundError):
            await service.get(99999)

        archived = await service.archive(first.id, audit_context=_AUDIT_CONTEXT)
        assert archived.is_active is False

    await manager.dispose()


@pytest.mark.asyncio
async def test_import_service_reports_duplicate_sku_mismatch_and_missing_product(
    tmp_path: Path,
) -> None:
    manager = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'imports.db'}")
    async with manager.engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    provider = ManualImportProvider()
    async with manager.session() as session:
        product_service = ProductService(session)
        product = await product_service.create(
            _product("existing"),
            audit_context=_AUDIT_CONTEXT,
        )
        import_service = ImportService(session)
        duplicate = provider.import_products_csv(
            b"offer_id,sku,name,current_price\nexisting,sku-existing,Duplicate,100.00\n"
        )
        duplicate_result = await import_service.import_products(
            duplicate,
            audit_context=_AUDIT_CONTEXT,
        )
        assert duplicate_result.success_count == 0
        assert duplicate_result.errors[0].field == "offer_id"

        wrong_sku = provider.import_snapshots_json(
            b'[{"offer_id":"existing","sku":"wrong","seller_external_id":"seller",'
            b'"seller_name":"Seller","price":"90.00",'
            b'"captured_at":"2026-07-23T08:00:00Z","source":"manual",'
            b'"source_reference":"ticket"}]'
        )
        snapshot_result = await import_service.import_snapshots(
            wrong_sku,
            audit_context=_AUDIT_CONTEXT,
        )
        assert snapshot_result.success_count == 0
        assert "does not match" in snapshot_result.errors[0].message

        with pytest.raises(NotFoundError):
            await import_service.list_snapshots(99999, offset=0, limit=10)
        assert await import_service.list_snapshots(product.id, offset=0, limit=10) == []

    await manager.dispose()
