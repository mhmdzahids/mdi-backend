import io
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import pytest
from fastapi import HTTPException, UploadFile
from PIL import Image
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.models import Base, Permission, Role, RolePermission, User, UserRole
from app.rbac import require_any_permission
from app.routers import pos as pos_router


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_payment_settings_and_qris_upload(tmp_path, monkeypatch):
    monkeypatch.setattr(pos_router, "UPLOAD_POS_DIR", str(tmp_path / "pos"))

    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_maker = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    async with session_maker() as db:
        role_kasir = Role(name="Kasir", description="Kasir", is_system=True)
        perm_view = Permission(code="pos:view", name="Lihat POS", feature="pos", action="view")
        user_kasir = User(username="opr_kasir", full_name="Siti Kasir", password_hash="x", is_superadmin=False)
        user_admin = User(username="superadmin", full_name="Admin", password_hash="x", is_superadmin=True)
        db.add_all([role_kasir, perm_view, user_kasir, user_admin])
        await db.flush()
        db.add(RolePermission(role_id=role_kasir.id, permission_id=perm_view.id))
        db.add(UserRole(user_id=user_kasir.id, role_id=role_kasir.id))
        await db.commit()

        kasir_ctx = {"user_id": user_kasir.id, "sub": "opr_kasir", "username": "opr_kasir", "is_superadmin": False, "is_active": True}
        admin_ctx = {"user_id": user_admin.id, "sub": "superadmin", "username": "superadmin", "is_superadmin": True, "is_active": True}

        # 1. Kasir may read settings
        initial = await pos_router.get_store_payment_settings(_auth=kasir_ctx, db=db)
        assert initial["qris_image_url"] is None
        assert initial["bank_accounts"] == []

        # 2. Admin permission dependency blocks Kasir (403)
        checker = require_any_permission("admin_users:update", "admin_roles:update")
        from starlette.requests import Request
        req = Request({"type": "http", "method": "PUT", "path": "/api/v1/pos/payment-settings", "headers": [], "client": ("127.0.0.1", 0)})
        with pytest.raises(HTTPException) as exc:
            await checker(request=req, current_user=kasir_ctx, db=db)
        assert exc.value.status_code == 403

        # 3. Admin updates editable bank accounts and store receipt info
        updated = await pos_router.update_store_payment_settings(
            payload=pos_router.UpdatePaymentSettingsRequest(
                bank_accounts=[
                    pos_router.BankAccountItem(bank_name="BCA", account_number="1234567890", account_name="Toko Dimsum"),
                ],
                store_address="Jl. Raya Pabrik Dimsum No. 10",
                store_phone="0812-9988-7766",
            ),
            current_user=admin_ctx,
            db=db,
        )
        assert updated["bank_accounts"] == [
            {"bank_name": "BCA", "account_number": "1234567890", "account_name": "Toko Dimsum"}
        ]
        assert updated["store_address"] == "Jl. Raya Pabrik Dimsum No. 10"
        assert updated["store_phone"] == "0812-9988-7766"

        # 4. Admin uploads PNG QRIS
        buf = io.BytesIO()
        Image.new("RGB", (32, 32), color=(0, 0, 0)).save(buf, format="PNG")
        buf.seek(0)
        upload = UploadFile(filename="qris.png", file=buf)
        res_up = await pos_router.upload_store_qris_png(file=upload, current_user=admin_ctx, db=db)
        assert res_up["qris_image_url"].endswith(".png")

        # 5. Kasir now sees updated QRIS PNG, bank account, and store receipt info
        after = await pos_router.get_store_payment_settings(_auth=kasir_ctx, db=db)
        assert after["qris_image_url"] == res_up["qris_image_url"]
        assert len(after["bank_accounts"]) == 1
        assert after["bank_accounts"][0]["account_number"] == "1234567890"
        assert after["store_address"] == "Jl. Raya Pabrik Dimsum No. 10"
        assert after["store_phone"] == "0812-9988-7766"

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()
