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


def test_integrated_sales_uses_priority_sources_and_marks_erp_excluded_malls(tmp_path, monkeypatch):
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
        db.add(
            dbm.NaverCommerceProductSalesDaily(
                date=date(2026, 1, 5),
                product_id=3,
                source="togle_dispatch",
                product_name="ERP 제외 SKU",
                platform="기타쇼핑몰",
                mall_name="R)기타 미용실",
                order_count=1,
                quantity=1,
                amount=600,
            )
        )
        db.add(
            dbm.SalesMallAmountDaily(
                id=5,
                sales_date=date(2026, 1, 5),
                mall="기타쇼핑몰",
                mall_name="R)기타 미용실",
                order_count=7,
                product_payment_amount=7000,
                shipping_amount=0,
                order_amount=7000,
                fee_amount=0,
                settlement_amount=0,
                source="togle_mall_amount_daily",
                source_file_name="erp-excluded-overlap.xlsx",
                source_file_sha256="e",
                source_zip_sha256="z",
                source_row_number=2,
                source_row_hash="h5",
            )
        )
        db.commit()

        result = main._sales_integrated_dashboard(db=db, date_from=date(2026, 1, 1), date_to=date(2026, 1, 5), limit_products=10)

    assert result["source_used"] == "integrated"
    assert result["totals"]["amount"] == 11600
    assert {row["date"]: row["amount"] for row in result["daily"]} == {
        "2026-01-01": 1000,
        "2026-01-02": 2000,
        "2026-01-03": 3000,
        "2026-01-04": 5000,
        "2026-01-05": 600,
    }
    reasons = {row["reason"] for row in result["excluded_sources"]}
    assert "superseded_by:smartstore_direct" in reasons
    assert "superseded_by:togle_sku" in reasons
    assert "held_owner_review_required" not in reasons
    assert result["integration_policy"]["erp_excluded_mall_names"] == ["R)기타 미용실", "로아글로벌 주식회사"]
    malls = {row["mall_name"]: row for row in result["malls"]}
    assert malls["로아글로벌 주식회사"]["erp_transfer_allowed"] is False
    assert malls["R)기타 미용실"]["erp_transfer_allowed"] is False



def test_cafe24_korean_store_name_counts_in_cafe24_card(tmp_path, monkeypatch):
    # Owner 2026-12-10: togle "한국어 쇼핑몰" under the 카페24 group is the same Sujata homepage as "카페24".
    main, dbm = _load_modules(tmp_path, monkeypatch)
    d = date(2026, 2, 1)

    def sku(pid, group, mall, amount):
        return dbm.NaverCommerceProductSalesDaily(
            date=d, product_id=pid, source="togle_dispatch", product_name=f"상품{pid}", platform=group,
            mall_name=mall, order_count=1, quantity=1, amount=amount)

    with dbm.SessionLocal() as db:
        db.add_all([sku(1, "카페24", "한국어 쇼핑몰", 2000), sku(2, "카페24", "카페24", 3000), sku(3, "기타쇼핑몰", "한국어 쇼핑몰", 700)])
        db.add(dbm.SalesMallAmountDaily(
            id=1, sales_date=d, mall="카페24", mall_name="카페24", order_count=2, product_payment_amount=5000,
            shipping_amount=0, order_amount=5000, fee_amount=0, settlement_amount=0, source="togle_mall_amount_daily",
            source_file_name="cafe24.xlsx", source_file_sha256="a", source_zip_sha256="z", source_row_number=2,
            source_row_hash="h1"))
        db.commit()
        result = main._sales_integrated_dashboard(db=db, date_from=d, date_to=d, limit_products=10)

    malls = {row["mall_key"]: row for row in result["malls"]}
    assert malls["togle:카페24|카페24"]["amount"] == 5000
    assert malls["togle:카페24|카페24"]["mall_name"] == "카페24"
    assert "togle:카페24|한국어 쇼핑몰" not in malls
    assert malls["togle:기타쇼핑몰|한국어 쇼핑몰"]["amount"] == 700
    assert result["totals"]["amount"] == 5700
    assert main._sales_integrated_exact_mall_key(mall="카페24", mall_name=" 한국어  쇼핑몰 ") == ("togle:카페24|카페24", "카페24")
