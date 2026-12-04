import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import selectinload

from app.models import Base, LotTracking, POSOrder, Product
from app.routers.pos import (
    CreateQueueOrderRequest,
    DirectCheckoutRequest,
    DirectOrderItem,
    DirectScannedLot,
    create_queue_order,
    direct_checkout,
)


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_queue_order_preserves_partial_scanned_lots_and_static_qris_checkout():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_maker = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    cashier = {"id": "1", "username": "opr_kasir", "full_name": "Siti Kasir"}

    async with session_maker() as db:
        db.add(Product(id="FG_MIKA", name="Dimsum Mika", spec="50 Pcs / Mika", price=45000))
        for i in range(1, 7):
            db.add(
                LotTracking(
                    lot_qr_code=f"FG-MIKA-0{i}",
                    lot_type="FG_MIKA",
                    current_status="IN_SALES_STOCK",
                    current_station="SALES_STATION",
                    quantity=1,
                    unit="PACK",
                )
            )
        await db.commit()

        # 1. Queue order with 5 ordered and 4 already scanned
        queue_payload = CreateQueueOrderRequest(
            order_no="OFF-TEST-01",
            channel="OFFLINE",
            customer_name="Walk-in",
            payment_method="CASH",
            amount_paid=225000,
            items=[DirectOrderItem(product_id="FG_MIKA", product_name="Dimsum Mika", qty=5, price=45000)],
            scanned_lots=[
                DirectScannedLot(lot_qr_code=f"FG-MIKA-0{i}", product_id="FG_MIKA", product_name="Dimsum Mika")
                for i in range(1, 5)
            ],
        )
        res_q = await create_queue_order(payload=queue_payload, current_user=cashier, db=db)
        assert res_q["success"] is True

        ord_q = (
            await db.execute(
                select(POSOrder)
                .options(selectinload(POSOrder.items), selectinload(POSOrder.scanned_lots))
                .where(POSOrder.id == res_q["order_id"])
            )
        ).scalar_one()
        assert ord_q.total_items == 5
        assert ord_q.total_scanned == 4
        assert ord_q.items[0].qty_scanned == 4
        assert len(ord_q.scanned_lots) == 4

        # 2. Static QRIS-TOKO checkout for multiple orders succeeds without payment_ref collision
        for idx, lot_code in enumerate(["FG-MIKA-05", "FG-MIKA-06"], start=1):
            res_d = await direct_checkout(
                payload=DirectCheckoutRequest(
                    customer_name=f"Buyer {idx}",
                    payment_method="QRIS",
                    amount_paid=45000,
                    payment_ref="QRIS-TOKO",
                    items=[DirectOrderItem(product_id="FG_MIKA", product_name="Dimsum Mika", qty=1, price=45000)],
                    scanned_lots=[DirectScannedLot(lot_qr_code=lot_code, product_id="FG_MIKA", product_name="Dimsum Mika")],
                ),
                current_user=cashier,
                db=db,
            )
            assert res_d["success"] is True
            assert res_d["order"]["payment_method"] == "QRIS"

    await engine.dispose()
