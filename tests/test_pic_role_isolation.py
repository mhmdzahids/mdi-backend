import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import selectinload

from app.models import Base, Role, User
from app.rbac_seed import seed_rbac_data


EXPECTED_PIC_SINGLE_ROLE = {
    "pic_daging": "Produksi Giling & Mix",
    "pic_bumbu": "Produksi Bumbu",
    "pic_kulit": "Produksi Kulit Pangsit",
    "pic_saos": "Produksi Saos",
    "pic_cetak": "Meja Cetak",
    "pic_packing": "Meja Packing",
    "pic_gudang": "Gudang / Penerima Barang",
    "pic_kasir": "PIC Kasir",
}

FORBIDDEN_VIEW_BY_PIC = {
    "pic_daging": {"plan:view", "ppic_recap:view", "inbound:view", "seasoning:view", "wrapper:view", "sauce:view", "prod2_assembly:view", "prod2_packing:view", "freezer_sales:view", "pos:view"},
    "pic_bumbu": {"plan:view", "ppic_recap:view", "inbound:view", "meat:view", "wrapper:view", "sauce:view", "prod2_assembly:view", "prod2_packing:view", "freezer_sales:view", "pos:view"},
    "pic_kulit": {"plan:view", "ppic_recap:view", "inbound:view", "meat:view", "seasoning:view", "sauce:view", "prod2_assembly:view", "prod2_packing:view", "freezer_sales:view", "pos:view"},
    "pic_saos": {"plan:view", "ppic_recap:view", "inbound:view", "meat:view", "seasoning:view", "wrapper:view", "prod2_assembly:view", "prod2_packing:view", "freezer_sales:view", "pos:view"},
    "pic_cetak": {"plan:view", "ppic_recap:view", "inbound:view", "meat:view", "seasoning:view", "wrapper:view", "sauce:view", "prod2_packing:view", "freezer_sales:view", "pos:view"},
    "pic_packing": {"plan:view", "ppic_recap:view", "inbound:view", "meat:view", "seasoning:view", "wrapper:view", "sauce:view", "prod2_assembly:view", "freezer_sales:view", "pos:view"},
    "pic_gudang": {"plan:view", "ppic_recap:view", "meat:view", "seasoning:view", "wrapper:view", "sauce:view", "prod2_assembly:view", "prod2_packing:view", "pos:view"},
    "pic_kasir": {"plan:view", "ppic_recap:view", "inbound:view", "meat:view", "seasoning:view", "wrapper:view", "sauce:view", "prod2_assembly:view", "prod2_packing:view", "freezer_sales:view"},
}


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_pic_accounts_receive_single_division_role_without_viewer():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_maker = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    async with session_maker() as db:
        await seed_rbac_data(db)

        users_res = await db.execute(
            select(User).options(selectinload(User.roles).selectinload(Role.permissions))
        )
        users_by_name = {u.username: u for u in users_res.scalars().all()}

        for username, expected_role in EXPECTED_PIC_SINGLE_ROLE.items():
            user = users_by_name[username]
            role_names = [r.name for r in user.roles]
            assert role_names == [expected_role], f"{username} unexpected roles: {role_names}"
            perms = {p.code for r in user.roles for p in r.permissions}
            leaked = perms & FORBIDDEN_VIEW_BY_PIC[username]
            assert not leaked, f"{username} leaked cross-division perms: {leaked}"

        assert [r.name for r in users_by_name["ppic_ayu"].roles] == ["PPIC"]
        assert "Viewer" in [r.name for r in users_by_name["supervisor"].roles]

    await engine.dispose()


@pytest.mark.anyio
async def test_seed_rbac_strips_legacy_viewer_role_from_existing_pic_users():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_maker = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    async with session_maker() as db:
        await seed_rbac_data(db)
        viewer_role = (await db.execute(select(Role).where(Role.name == "Viewer"))).scalar_one()

        for username in EXPECTED_PIC_SINGLE_ROLE:
            u = (
                await db.execute(
                    select(User).options(selectinload(User.roles)).where(User.username == username)
                )
            ).scalar_one()
            if viewer_role not in u.roles:
                u.roles.append(viewer_role)
        await db.commit()

        await seed_rbac_data(db)

        for username, expected_role in EXPECTED_PIC_SINGLE_ROLE.items():
            u = (
                await db.execute(
                    select(User).options(selectinload(User.roles)).where(User.username == username)
                )
            ).scalar_one()
            assert [r.name for r in u.roles] == [expected_role]

    await engine.dispose()
