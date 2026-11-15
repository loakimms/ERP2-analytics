from datetime import date
import importlib
import sys


def _load_modules(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'sales_integrated.db'}")
    for name in ("main", "db"):
        sys.modules.pop(name, None)
    db = importlib.import_module("db")
    db.Base.metadata.create_all(db.engine)
    main = importlib.import_module("main")
    return main, db


def test_integrated_sales_uses_higher_priority_source_and_holds_owner_review_malls(tmp_path, monkeypatch):
    main, dbm = _load_modules(tmp_path, monkeypatch)

    with dbm.SessionLocal() as db:
        db.add(
            dbm.NaverCommerceProductSalesDaily(
                date=date(2026, 1, 1),
                product_id=1,
                source="commerce_orders",
                product_name="스마트스토어 직접",
                order_count=1,
                quantity=1,
                amount=1000,
            )
        )
        db.add(
            dbm.NaverCommerceProductSalesDaily(
                date=date(2026, 1, 3),
                product_id=2,
                source="togle_dispatch",
                product_name="토글 SKU",
                platform="11번가",
                mall_name="R_11번가",
                order_count=3,
                quantity=3,
                amount=3000,
            )
        )
        db.add(
            dbm.SalesMallAmountDaily(
                id=1,
                sales_date=date(2026, 1, 1),
                mall="스마트 스토어",
                mall_name="스마트스토어",
                order_count=9,
                product_payment_amount=9000,
                shipping_amount=0,
                order_amount=9000,
                fee_amount=0,
                settlement_amount=0,
                source="togle_mall_amount_daily",
                source_file_name="smartstore.xlsx",
                source_file_sha256="a",
                source_zip_sha256="z",
                source_row_number=2,
                source_row_hash="h1",
            )
        )
        db.add(
            dbm.SalesMallAmountDaily(
                id=2,
                sales_date=date(2026, 1, 2),
                mall="카페24",
                mall_name="카페24",
                order_count=2,
                product_payment_amount=2000,
                shipping_amount=0,
                order_amount=2000,
                fee_amount=0,
                settlement_amount=0,
                source="togle_mall_amount_daily",
                source_file_name="cafe24.xlsx",
                source_file_sha256="b",
                source_zip_sha256="z",
                source_row_number=2,
                source_row_hash="h2",
            )
        )
        db.add(
            dbm.SalesMallAmountDaily(
                id=3,
                sales_date=date(2026, 1, 3),
                mall="11번가",
                mall_name="R_11번가",
                order_count=8,
                product_payment_amount=8000,
                shipping_amount=0,
                order_amount=8000,
                fee_amount=0,
                settlement_amount=0,
                source="togle_mall_amount_daily",
                source_file_name="11st.xlsx",
                source_file_sha256="c",
                source_zip_sha256="z",
                source_row_number=2,
                source_row_hash="h3",
            )
        )
        db.add(
            dbm.SalesMallAmountDaily(
                id=4,
                sales_date=date(2026, 1, 4),
                mall="기타쇼핑몰",
                mall_name="로아글로벌 주식회사",
                order_count=5,
                product_payment_amount=5000,
                shipping_amount=0,
                order_amount=5000,
                fee_amount=0,
                settlement_amount=0,
                source="togle_mall_amount_daily",
                source_file_name="held.xlsx",
                source_file_sha256="d",
                source_zip_sha256="z",
                source_row_number=2,
                source_row_hash="h4",
            )
        )
        db.commit()

        result = main._sales_integrated_dashboard(db=db, date_from=date(2026, 1, 1), date_to=date(2026, 1, 4), limit_products=10)

    assert result["source_used"] == "integrated"
    assert result["totals"]["amount"] == 6000
    assert {row["date"]: row["amount"] for row in result["daily"]} == {
        "2026-01-01": 1000,
        "2026-01-02": 2000,
        "2026-01-03": 3000,
    }
    reasons = {row["reason"] for row in result["excluded_sources"]}
    assert "superseded_by:smartstore_direct" in reasons
    assert "superseded_by:togle_sku" in reasons
    assert "held_owner_review_required" in reasons

