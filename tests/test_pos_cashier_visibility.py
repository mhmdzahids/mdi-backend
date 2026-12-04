import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import pytest
from datetime import datetime
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession

from app.models import Base, POSOrder, POSOrderItem, Permission, Role, RolePermission, User, UserRole
from app.routers.pos import list_orders, get_daily_pos_summary


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_kasir_sees_transaction_amounts_but_not_cumulative_revenue():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_maker = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    async with session_maker() as db:
        role = Role(name="Kasir", description="Kasir", is_system=True)
        perm_view = Permission(code="pos:view", name="Lihat POS", feature="pos", action="view")
        user = User(username="opr_kasir", full_name="Siti Kasir", password_hash="x", is_superadmin=False)
        db.add_all([role, perm_view, user])
        await db.flush()
        db.add(RolePermission(role_id=role.id, permission_id=perm_view.id))
        db.add(UserRole(user_id=user.id, role_id=role.id))

        now = datetime.now()
        order = POSOrder(
            id="ORD-TEST-001",
            order_no="ORD-TEST-001",
            channel="OFFLINE",
            customer_name="Walk-in",
            status="COMPLETED",
            total_items=2,
            total_scanned=2,
            total_amount=90000,
            payment_method="CASH",
            amount_paid=100000,
            cashier_id=str(user.id),
            cashier_name="Siti Kasir",
            created_at=now,
            completed_at=now,
        )
        db.add(order)
        await db.flush()
        db.add(POSOrderItem(
            order_id=order.id,
            product_id="FG_MIKA",
            product_name="Dimsum Mika",
            qty_ordered=2,
            qty_scanned=2,
            unit_price=45000,
            subtotal=90000,
        ))
        order_legacy = POSOrder(
            id="ORD-TEST-002",
            order_no="ORD-TEST-002",
            channel="OFFLINE",
            customer_name="Walk-in",
            status="COMPLETED",
            total_items=3,
            total_scanned=0,
            total_amount=135000,
            payment_method="CASH",
            amount_paid=135000,
            cashier_id=str(user.id),
            cashier_name="Siti Kasir",
            created_at=now,
            completed_at=now,
        )
        db.add(order_legacy)
        await db.commit()

        cashier_user = {"user_id": user.id, "sub": "opr_kasir", "username": "opr_kasir", "is_superadmin": False}
        orders = await list_orders(status_filter="ALL", channel_filter=None, limit=50, current_user=cashier_user, db=db)
        assert len(orders) == 2
        orders_by_no = {o["order_no"]: o for o in orders}
        assert orders_by_no["ORD-TEST-001"]["total_amount"] == 90000
        assert orders_by_no["ORD-TEST-001"]["amount_paid"] == 100000
        assert orders_by_no["ORD-TEST-001"]["items"][0]["unit_price"] == 45000
        assert orders_by_no["ORD-TEST-001"]["items"][0]["subtotal"] == 90000

        summary = await get_daily_pos_summary(current_user=cashier_user, db=db)
        assert summary["can_view_revenue"] is False
        assert summary["total_revenue"] is None
        assert summary["total_transactions"] == 2
        assert summary["total_packs_sold"] == 5

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()
