import csv
import io
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import write_audit_event
from app.core.auth_rbac import ActorContext
from app.core.exceptions import M7Error
from app.modules.m0_catalog.models import M0Inventory, M0Order, M0Product, M0Shop
from app.modules.m0_catalog.schemas import StocktakeReq


class InventoryService:
    async def list_inventory(self, session: AsyncSession, org_id: str) -> list[dict]:
        rows = (
            await session.scalars(select(M0Inventory).where(M0Inventory.org_id == org_id).order_by(M0Inventory.sku))
        ).all()
        # 商品图片按 SKU 建立映射，库存行带出商品的真实图片
        product_rows = (
            await session.scalars(select(M0Product).where(M0Product.org_id == org_id))
        ).all()
        image_by_sku = {}
        for p in product_rows:
            image_by_sku[p.sku] = p.image_url

        result = []
        for r in rows:
            result.append(
                {
                    "inv_id": r.inv_id,
                    "warehouse_code": r.warehouse_code,
                    "sku": r.sku,
                    "on_hand": r.on_hand,
                    "in_transit": r.in_transit,
                    "reserved": r.reserved,
                    "available": r.on_hand,
                    "last_stocktake_by": r.last_stocktake_by,
                    "image_url": image_by_sku.get(r.sku),
                }
            )
        return result

    async def submit_stocktake(
        self, session: AsyncSession, org_id: str, req: StocktakeReq, actor: ActorContext, trace_id: str
    ) -> dict:
        inv = await session.scalar(
            select(M0Inventory).where(
                M0Inventory.org_id == org_id,
                M0Inventory.warehouse_code == req.warehouse_code,
                M0Inventory.sku == req.sku,
            )
        )
        if inv:
            old_qty = inv.on_hand
            inv.on_hand = req.counted_qty
            inv.last_stocktake_by = actor.user_id
        else:
            old_qty = 0
            inv = M0Inventory(
                inv_id=f"inv_{uuid.uuid4().hex[:10]}",
                org_id=org_id,
                warehouse_code=req.warehouse_code,
                sku=req.sku,
                on_hand=req.counted_qty,
                in_transit=0,
                reserved=0,
                last_stocktake_by=actor.user_id,
            )
            session.add(inv)
        await write_audit_event(
            session,
            org_id=org_id,
            sku=req.sku,
            module="M0",
            action="STOCKTAKE_CALIBRATED",
            actor_id=actor.user_id,
            actor_role=actor.role,
            ok=True,
            sentence_zh=f"{actor.display_name} 完成 {req.warehouse_code} / {req.sku} 人工盘点（{old_qty} -> {req.counted_qty}，原因：{req.reason}）",
            trace_id=trace_id,
        )
        await session.commit()
        return {"sku": req.sku, "warehouse_code": req.warehouse_code, "on_hand": req.counted_qty}

    async def import_csv_orders(
        self,
        session: AsyncSession,
        org_id: str,
        csv_text: str,
        actor: ActorContext,
        trace_id: str,
        filename: str = "",
        source_type: str = "auto",
    ) -> dict:
        fn_lower = (filename or "").lower()
        mock_filename_hint = any(k in fn_lower for k in ("mock", "demo", "演示", "测试"))
        if source_type == "live" and mock_filename_hint:
            raise M7Error("M7-4221", f"文件名「{filename}」包含演示/测试标识，禁止作为实盘订单导入", http_status=422)

        reader = csv.DictReader(io.StringIO(csv_text.strip()))
        shop_rows = (await session.scalars(select(M0Shop).where(M0Shop.org_id == org_id))).all()
        shop_mock_map = {s.shop_id: s.is_mock for s in shop_rows}
        existing_oids = set(
            (await session.scalars(select(M0Order.order_id).where(M0Order.org_id == org_id))).all()
        )

        imported = 0
        skipped_duplicates = 0
        errors: list[dict] = []

        for line_no, row in enumerate(reader, start=2):
            sku = (row.get("sku") or "").strip().upper()
            if not sku:
                errors.append({"line": line_no, "message": "缺少 SKU"})
                continue
            raw_oid = (row.get("order_id") or "").strip()
            oid = raw_oid or f"ord_{uuid.uuid4().hex[:12]}"
            if oid in existing_oids:
                skipped_duplicates += 1
                continue
            try:
                qty = int(float(row.get("qty") or row.get("qty_raw") or 0))
                rev = float(row.get("revenue_usd") or row.get("revenue") or -1)
            except (TypeError, ValueError):
                errors.append({"line": line_no, "message": f"数字格式非法（sku={sku}）"})
                continue
            if qty <= 0 or rev < 0:
                errors.append({"line": line_no, "message": f"数量须大于 0 且营收非负（qty={qty}, rev={rev}）"})
                continue

            shop_id = (row.get("shop_id") or f"shop_amz_us_{org_id}").strip()
            raw_mock = (row.get("is_mock") or "").strip().lower()
            if source_type == "mock" or mock_filename_hint:
                is_mock = True
            elif raw_mock in ("true", "1", "yes"):
                is_mock = True
            elif raw_mock in ("false", "0", "no"):
                is_mock = False
            else:
                is_mock = shop_mock_map.get(shop_id, False)

            dt = (row.get("order_date") or row.get("date") or "2026-11-18")[:10]
            st = (row.get("status") or "SETTLED").strip().upper()
            session.add(
                M0Order(
                    order_id=oid,
                    org_id=org_id,
                    shop_id=shop_id,
                    sku=sku,
                    order_date=dt,
                    qty=qty,
                    revenue_usd=round(rev, 2),
                    is_mock=is_mock,
                    status=st,
                )
            )
            existing_oids.add(oid)
            imported += 1

        await write_audit_event(
            session,
            org_id=org_id,
            module="M0",
            action="CSV_IMPORTED",
            actor_id=actor.user_id,
            actor_role=actor.role,
            ok=True,
            sentence_zh=f"{actor.display_name} 导入订单 CSV（新增 {imported} 单，去重跳过 {skipped_duplicates} 单，错误 {len(errors)} 行）",
            trace_id=trace_id,
        )
        await session.commit()
        return {"imported": imported, "skipped_duplicates": skipped_duplicates, "errors": errors}
