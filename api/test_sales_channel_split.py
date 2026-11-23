import io
import json
import os
import unittest
from datetime import date, datetime, timezone
from unittest.mock import patch

from fastapi.testclient import TestClient
from openpyxl import Workbook

import main
import sales_channel_split as cs
from db import (
    NaverCommerceProductOrderRaw,
    NaverCommerceProductSalesDaily,
    SessionLocal,
    engine,
    init_db,
    replace_naver_commerce_product_sales_daily_in_session,
)
from online_sales_import import parse_coupang_wing_metrics_xlsx

D = date(2026, 10, 5)


def _drop_channel_tables() -> None:
    cs.CHANNEL_SPLIT_METADATA.drop_all(bind=engine, checkfirst=True)
    cs.reset_schema_cache()


def _legacy_rows(source: str, d: date = D) -> list[tuple]:
    with SessionLocal() as s:
        rows = (
            s.query(NaverCommerceProductSalesDaily)
            .filter(NaverCommerceProductSalesDaily.date == d, NaverCommerceProductSalesDaily.source == source)
            .order_by(NaverCommerceProductSalesDaily.product_id)
            .all()
        )
        return [
            (r.product_id, r.product_name, r.option_name, r.order_count, r.quantity, round(float(r.amount or 0), 6),
             r.refund_quantity, round(float(r.refund_amount or 0), 6), r.source_file_sha256)
            for r in rows
        ]


def _channel_rows(source: str, d: date = D) -> list[dict]:
    with SessionLocal() as s:
        t = cs.channel_daily_table
        return [dict(r) for r in s.execute(t.select().where(t.c.date == d, t.c.source == source)).mappings()]


def _naver_item(po_id: str, attr: str | None, **extra) -> dict:
    po = {"productOrderId": po_id, "productOrderStatus": "PAYED", "shippingAddress": {"name": "홍길동", "tel1": "010-0000-0000"},
          "shippingMemo": "문 앞", "takingAddress": {"baseAddress": "서울"}}
    if attr is not None:
        po["deliveryAttributeType"] = attr
    po.update(extra)
    return {"productOrder": po, "order": {"ordererName": "홍길동", "ordererTel": "010-1111-1111"}}


def _wing_xlsx(rows: list[dict], with_method: bool = True) -> bytes:
    wb = Workbook()
    ws = wb.active
    header = ["옵션ID", "옵션명", "상품명", "등록상품ID", "카테고리", "매출(원)", "주문", "판매량", "총 판매수", "총 취소된 상품수", "총 취소금액(원)"]
    if with_method:
        header.append("판매방식")
    ws.append(header)
    for r in rows:
        line = [r["opt"], r.get("option_name", "옵션"), r.get("name", "상품"), 1, "식품", r["amount"], r["orders"], r["qty"], r["qty"] + r.get("cancel_qty", 0),
                r.get("cancel_qty", 0), r.get("cancel_amount", 0)]
        if with_method:
            line.append(r.get("method", ""))
        ws.append(line)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


class ChannelSplitBase(unittest.TestCase):
    def setUp(self) -> None:
        init_db()
        _drop_channel_tables()
        with SessionLocal() as s:
            s.query(NaverCommerceProductSalesDaily).delete(synchronize_session=False)
            s.query(NaverCommerceProductOrderRaw).delete(synchronize_session=False)
            s.commit()
        cs.reset_rate_limit()

    def tearDown(self) -> None:
        _drop_channel_tables()

    def _seed_naver_raw(self) -> None:
        with SessionLocal() as s:
            s.add_all([
                NaverCommerceProductOrderRaw(product_order_id="PO1", payment_date=D, order_date=D, product_id=111, product_name="상품A", quantity=2, amount_paid=10000),
                NaverCommerceProductOrderRaw(product_order_id="PO2", payment_date=D, order_date=D, product_id=111, product_name="상품A", quantity=1, amount_paid=5000),
                NaverCommerceProductOrderRaw(product_order_id="PO3", payment_date=D, order_date=D, product_id=222, product_name="상품B", quantity=3, amount_paid=12000),
                NaverCommerceProductOrderRaw(product_order_id="PO4", payment_date=D, order_date=D, product_id=222, product_name="상품B", quantity=1, amount_paid=4000),
                NaverCommerceProductOrderRaw(product_order_id="PO5", payment_date=None, order_date=D, product_id=333, product_name="상품C", quantity=1, amount_paid=3000),
                NaverCommerceProductOrderRaw(product_order_id="PO6", payment_date=D, order_date=D, product_id=0, product_name="미상", quantity=9, amount_paid=99999),
            ])
            s.commit()


class ChannelCodeTest(unittest.TestCase):
    def test_naver_codes_keep_unknown_raw_value(self) -> None:
        self.assertEqual(cs.naver_channel("NORMAL"), ("SS_NORMAL", "NORMAL", cs.CONFIRMED))
        self.assertEqual(cs.naver_channel("TODAY"), ("SS_TODAY", "TODAY", cs.CONFIRMED))
        self.assertEqual(cs.naver_channel("ARRIVAL_GUARANTEE")[0], "SS_ARRIVAL_GUARANTEE")
        self.assertEqual(cs.naver_channel("SELLER_GUARANTEE")[0], "SS_SELLER_GUARANTEE")
        self.assertEqual(cs.naver_channel("OPTION_TODAY"), ("SS_OTHER", "OPTION_TODAY", cs.OTHER_CODE))
        self.assertEqual(cs.naver_channel(None), ("SS_UNCONFIRMED", "", cs.UNCONFIRMED))

    def test_coupang_codes(self) -> None:
        self.assertEqual(cs.coupang_channel("판매자배송"), ("CP_SELLER_DELIVERY", "판매자배송", cs.CONFIRMED))
        self.assertEqual(cs.coupang_channel(" 로켓그로스 "), ("CP_ROCKET_GROWTH", "로켓그로스", cs.CONFIRMED))
        self.assertEqual(cs.coupang_channel("로켓배송"), ("CP_OTHER", "로켓배송", cs.OTHER_CODE))
        self.assertEqual(cs.coupang_channel(""), ("CP_UNCONFIRMED", "", cs.UNCONFIRMED))


class ChannelGroupTest(unittest.TestCase):
    def test_smartstore_two_groups(self) -> None:
        self.assertEqual(cs.channel_group("SS_ARRIVAL_GUARANTEE"), "SS_N_DELIVERY")
        self.assertEqual(cs.channel_group("SS_TODAY"), "SS_GENERAL")
        self.assertEqual(cs.channel_group("SS_NORMAL"), "SS_GENERAL")
        for code in ("SS_SELLER_GUARANTEE", "SS_OTHER", "SS_UNCONFIRMED", "CP_OTHER", "CP_UNCONFIRMED"):
            self.assertEqual(cs.channel_group(code), "UNCLASSIFIED")
        self.assertEqual(cs.channel_group("CP_ROCKET_GROWTH"), "CP_ROCKET_GROWTH")
        self.assertEqual(sorted(cs.channel_group_codes("SS_GENERAL")), ["SS_NORMAL", "SS_TODAY"])


class DetailExtractionTest(unittest.TestCase):
    def test_allow_list_only_and_allowed_ids(self) -> None:
        items = [_naver_item("PO1", "TODAY", itemNo="9001", productOption="색상: 빨강"), _naver_item("PO9", "NORMAL")]
        out = cs.extract_commerce_order_details(items, allowed_ids={"PO1"})
        self.assertEqual(len(out), 1)
        rec = out[0]
        self.assertEqual(set(rec) - {"product_order_id", "captured_at"}, set(cs._DETAIL_FIELDS))
        blob = json.dumps(rec, default=str, ensure_ascii=False)
        for pii in ("홍길동", "010-", "서울", "문 앞"):
            self.assertNotIn(pii, blob)
        self.assertEqual(rec["delivery_attribute_type"], "TODAY")
        self.assertEqual(rec["item_no"], "9001")


class ItemKeyTest(unittest.TestCase):
    def test_key_priority_and_no_collision_between_options(self) -> None:
        k1, b1 = cs.naver_item_key(1, {"item_no": "A", "option_manage_code": "X", "product_option": "빨강"})
        self.assertEqual((k1, b1), ("1|item:A", "ITEM_NO"))
        k2, _ = cs.naver_item_key(1, {"option_manage_code": "X"})
        k3, b3 = cs.naver_item_key(1, {"product_option": "색상: 빨강"})
        k4, _ = cs.naver_item_key(1, {"product_option": "색상: 파랑"})
        k5, b5 = cs.naver_item_key(1, None)
        self.assertEqual(b3, "OPTION_NAME")
        self.assertEqual(b5, "PRODUCT_ONLY")
        self.assertEqual(len({k1, k2, k3, k4, k5}), 5)
        self.assertNotEqual(cs.naver_item_key(1, {"item_no": "A"})[0], cs.naver_item_key(2, {"item_no": "A"})[0])


class NaverAggregationTest(ChannelSplitBase):
    def test_schema_absent_runs_legacy_only(self) -> None:
        self._seed_naver_raw()
        self.assertFalse(cs.schema_ready(engine))
        n = main._aggregate_product_sales_daily_from_commerce_raw(target_date=D, source="commerce_orders")
        self.assertEqual(n, 3)
        self.assertFalse(cs.schema_ready(engine))

    def test_legacy_identical_and_channel_sums_match(self) -> None:
        self._seed_naver_raw()
        main._aggregate_product_sales_daily_from_commerce_raw(target_date=D, source="commerce_orders")
        legacy_without = _legacy_rows("commerce_orders")

        cs.create_tables_for_tests(engine)
        main._channel_split_capture_commerce_details(
            [_naver_item("PO1", "TODAY", itemNo="I1"), _naver_item("PO2", "NORMAL", itemNo="I1"),
             _naver_item("PO3", "HOPE", productOption="맛: 매운맛"), _naver_item("PO6", "NORMAL")],
            [{"product_order_id": x} for x in ("PO1", "PO2", "PO3", "PO6")],
        )
        n = main._aggregate_product_sales_daily_from_commerce_raw(target_date=D, source="commerce_orders")
        self.assertEqual(n, 3)
        self.assertEqual(_legacy_rows("commerce_orders"), legacy_without)

        rows = _channel_rows("commerce_orders")
        legacy_sum = [sum(r[i] for r in legacy_without) for i in (3, 4, 5)]
        chan_sum = [sum(r[f] for r in rows) for f in ("order_count", "quantity")] + [sum(float(r["amount"]) for r in rows)]
        self.assertEqual(legacy_sum, chan_sum)
        by_code = {}
        for r in rows:
            by_code.setdefault(r["channel_code"], 0)
            by_code[r["channel_code"]] += r["order_count"]
        self.assertEqual(by_code, {"SS_TODAY": 1, "SS_NORMAL": 1, "SS_OTHER": 1, "SS_UNCONFIRMED": 2})
        other = [r for r in rows if r["channel_code"] == "SS_OTHER"][0]
        self.assertEqual(other["channel_raw_value"], "HOPE")
        self.assertEqual(other["item_key_basis"], "OPTION_NAME")
        for r in rows:
            self.assertIsNone(r["refund_quantity"])
            self.assertIsNone(r["refund_amount"])
            self.assertEqual(r["refund_basis"], "NOT_COLLECTED")
        self.assertEqual(len(rows), len({(r["channel_code"], r["channel_raw_value"], r["external_item_key"]) for r in rows}))

    def test_failure_rolls_back_legacy_and_channel_together(self) -> None:
        self._seed_naver_raw()
        cs.create_tables_for_tests(engine)
        main._aggregate_product_sales_daily_from_commerce_raw(target_date=D, source="commerce_orders")
        before_legacy, before_channel = _legacy_rows("commerce_orders"), len(_channel_rows("commerce_orders"))
        with SessionLocal() as s:
            s.add(NaverCommerceProductOrderRaw(product_order_id="PO7", payment_date=D, order_date=D, product_id=444, product_name="상품D", quantity=5, amount_paid=50000))
            s.commit()
        with patch.object(cs, "_replace_channel_rows", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                main._aggregate_product_sales_daily_from_commerce_raw(target_date=D, source="commerce_orders")
        self.assertEqual(_legacy_rows("commerce_orders"), before_legacy)
        self.assertEqual(len(_channel_rows("commerce_orders")), before_channel)

    def test_detail_capture_failure_never_raises(self) -> None:
        cs.create_tables_for_tests(engine)
        with patch.object(cs, "upsert_commerce_order_details", side_effect=RuntimeError("db down")):
            main._channel_split_capture_commerce_details([_naver_item("PO1", "NORMAL")], [{"product_order_id": "PO1"}])


class CoupangUploadTest(ChannelSplitBase):
    ROWS = [
        {"opt": 101, "amount": 10000, "orders": 2, "qty": 3, "method": "판매자배송", "cancel_qty": 1, "cancel_amount": 2000},
        {"opt": 102, "amount": 5000, "orders": 1, "qty": 1, "method": "로켓그로스"},
        {"opt": 103, "amount": 7000, "orders": 1, "qty": 2, "method": "로켓그로스"},
        {"opt": 104, "amount": 1000, "orders": 1, "qty": 1, "method": "신규방식"},
        {"opt": 105, "amount": 500, "orders": 1, "qty": 1, "method": ""},
    ]

    def _upload(self, client: TestClient, raw: bytes, name: str = "wing.xlsx"):
        return client.post("/sales/import/coupang-wing", data={"date_from": D.isoformat(), "date_to": D.isoformat()},
                           files={"file": (name, raw, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})

    def test_parser_reads_sales_method_optional(self) -> None:
        with_m = parse_coupang_wing_metrics_xlsx(_wing_xlsx(self.ROWS), target_date=D)
        without = parse_coupang_wing_metrics_xlsx(_wing_xlsx(self.ROWS, with_method=False), target_date=D)
        self.assertTrue(with_m["ok"] and without["ok"])
        self.assertEqual([r["sales_method_raw"] for r in with_m["rows"]], ["판매자배송", "로켓그로스", "로켓그로스", "신규방식", None])
        self.assertTrue(all(r["sales_method_raw"] is None for r in without["rows"]))

    def test_upload_legacy_identical_and_file_events_kept(self) -> None:
        raw = _wing_xlsx(self.ROWS)
        client = TestClient(main.app)
        r0 = self._upload(client, raw)
        self.assertEqual(r0.status_code, 200, r0.text)
        legacy_without = _legacy_rows("coupang_wing")

        cs.create_tables_for_tests(engine)
        r1 = self._upload(client, raw)
        r2 = self._upload(client, raw)
        self.assertEqual(r1.status_code, 200, r1.text)
        self.assertEqual(r1.json()["inserted_total"], r0.json()["inserted_total"])
        self.assertEqual(_legacy_rows("coupang_wing"), legacy_without)

        rows = _channel_rows("coupang_wing")
        for i, f in ((3, "order_count"), (4, "quantity"), (6, "refund_quantity")):
            self.assertEqual(sum(r[i] for r in legacy_without), sum(x[f] for x in rows))
        self.assertAlmostEqual(sum(r[5] for r in legacy_without), sum(float(x["amount"]) for x in rows))
        self.assertEqual({x["channel_code"] for x in rows}, {"CP_SELLER_DELIVERY", "CP_ROCKET_GROWTH", "CP_OTHER", "CP_UNCONFIRMED"})
        self.assertEqual(r2.json()["channel_split"]["channel_rows"], 5)

        with SessionLocal() as s:
            t = cs.file_import_table
            events = s.execute(t.select().where(t.c.target_date_from == D).order_by(t.c.id)).mappings().all()
        self.assertEqual(len(events), 2)
        self.assertEqual([e["is_current"] for e in events], [False, True])
        self.assertEqual(events[0]["file_sha256"], events[1]["file_sha256"])
        self.assertIsNotNone(events[0]["superseded_at"])

    def test_upload_failure_rolls_back_everything(self) -> None:
        cs.create_tables_for_tests(engine)
        client = TestClient(main.app)
        self.assertEqual(self._upload(client, _wing_xlsx(self.ROWS)).status_code, 200)
        before = (_legacy_rows("coupang_wing"), len(_channel_rows("coupang_wing")))
        changed = [dict(r, amount=r["amount"] * 2) for r in self.ROWS]
        with patch.object(cs, "_replace_channel_rows", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                self._upload(client, _wing_xlsx(changed))
        self.assertEqual((_legacy_rows("coupang_wing"), len(_channel_rows("coupang_wing"))), before)
        with SessionLocal() as s:
            self.assertEqual(s.query(cs.file_import_table).count(), 1)

    def test_backfill_requires_same_fingerprint_and_zero_diff(self) -> None:
        raw = _wing_xlsx(self.ROWS)
        client = TestClient(main.app)
        sha = self._upload(client, raw).json()["file_sha256"]
        cs.create_tables_for_tests(engine)
        legacy_before = _legacy_rows("coupang_wing")
        parsed = parse_coupang_wing_metrics_xlsx(raw, target_date=D)["rows"]
        with SessionLocal() as s:
            legacy = s.query(NaverCommerceProductSalesDaily).filter_by(date=D, source="coupang_wing").all()
            legacy_dicts = [{c.name: getattr(r, c.name) for c in NaverCommerceProductSalesDaily.__table__.columns} for r in legacy]

        bad = cs.backfill_coupang_channel_rows(SessionLocal, target_date=D, records=parsed, file_sha256="0" * 64, legacy_rows=legacy_dicts)
        self.assertEqual(bad["reason"], "fingerprint_mismatch")
        tampered = [dict(r, quantity=r["quantity"] + 1) if i == 0 else r for i, r in enumerate(parsed)]
        bad2 = cs.backfill_coupang_channel_rows(SessionLocal, target_date=D, records=tampered, file_sha256=sha, legacy_rows=legacy_dicts)
        self.assertEqual(bad2["reason"], "total_mismatch")
        self.assertEqual(_channel_rows("coupang_wing"), [])

        ok = cs.backfill_coupang_channel_rows(SessionLocal, target_date=D, records=parsed, file_sha256=sha, legacy_rows=legacy_dicts)
        self.assertTrue(ok["ok"])
        self.assertEqual(len(_channel_rows("coupang_wing")), 5)
        self.assertEqual(_legacy_rows("coupang_wing"), legacy_before)
        self.assertEqual({r["source_evidence"] for r in _channel_rows("coupang_wing")}, {cs.EVIDENCE_EXACT_SOURCE})
        with SessionLocal() as s:
            self.assertEqual(s.query(cs.file_import_table).count(), 0)


class CoupangReexportBackfillTest(ChannelSplitBase):
    CLEAN = [
        {"opt": 201, "amount": 10000, "orders": 2, "qty": 3, "method": "판매자배송", "cancel_qty": 1, "cancel_amount": 2000},
        {"opt": 202, "amount": 5000, "orders": 1, "qty": 1, "method": "로켓그로스"},
        {"opt": 203, "amount": 7000, "orders": 1, "qty": 2, "method": "로켓그로스"},
    ]

    def _upload(self, client: TestClient, rows: list[dict], d: date = D) -> str:
        r = client.post("/sales/import/coupang-wing", data={"date_from": d.isoformat(), "date_to": d.isoformat()},
                        files={"file": ("wing.xlsx", _wing_xlsx(rows), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["file_sha256"]

    def _reexport(self, rows: list[dict], d: date = D, sha: str = "b" * 64) -> dict:
        parsed = parse_coupang_wing_metrics_xlsx(_wing_xlsx(rows), target_date=d)["rows"]
        return cs.backfill_coupang_reexport_rows(SessionLocal, target_date=d, records=parsed, file_sha256=sha, legacy_model=NaverCommerceProductSalesDaily)

    def _stable(self, d: date = D) -> list[tuple]:
        return sorted(tuple((k, str(v)) for k, v in r.items() if k != "computed_at") for r in _channel_rows("coupang_wing", d))

    def test_strict_metrics_match_stores_both_fingerprints(self) -> None:
        client = TestClient(main.app)
        stored = self._upload(client, self.CLEAN)
        cs.create_tables_for_tests(engine)
        legacy_before = _legacy_rows("coupang_wing")

        self.assertEqual(self._reexport(self.CLEAN, sha=stored)["reason"], "fingerprint_matches_use_exact_path")
        relabeled = [dict(r, option_name="다른 표기") for r in self.CLEAN]
        ok = self._reexport(relabeled)
        self.assertTrue(ok["ok"], ok)
        self.assertEqual(ok["evidence"], cs.EVIDENCE_REEXPORT_METRICS)
        rows = _channel_rows("coupang_wing")
        self.assertEqual(len(rows), 3)
        self.assertEqual({(r["source_evidence"], r["source_file_sha256"], r["reference_file_sha256"]) for r in rows},
                         {(cs.EVIDENCE_REEXPORT_METRICS, "b" * 64, stored)})
        first = self._stable()
        self.assertTrue(self._reexport(relabeled)["ok"])
        self.assertEqual(self._stable(), first)
        self.assertEqual(_legacy_rows("coupang_wing"), legacy_before)

        cs.reset_rate_limit()
        with patch.dict(os.environ, {cs.ERP_TOKEN_ENV: "t"}):
            body = client.get(f"/erp/v1/channel-sku-sales?date_from={D}&date_to={D}", headers={cs.ERP_TOKEN_HEADER: "t"}).json()
        self.assertEqual({x["source_evidence"] for x in body["rows"]}, {cs.EVIDENCE_REEXPORT_METRICS})
        self.assertEqual({x["reference_file_sha256"] for x in body["rows"]}, {stored})
        self.assertIn("직접 증거 아님", body["usage_policy"]["source_evidence"])

    def test_every_failed_check_holds_without_writing(self) -> None:
        client = TestClient(main.app)
        self._upload(client, self.CLEAN)
        cs.create_tables_for_tests(engine)
        cases = {
            "option_metrics_mismatch": [dict(self.CLEAN[0], qty=4)] + self.CLEAN[1:],
            "option_set_mismatch": self.CLEAN[:2],
            "duplicate_option_rows": self.CLEAN + [dict(self.CLEAN[2], amount=0, orders=0, qty=0)],
            "sales_method_not_confirmed": [dict(self.CLEAN[0], method="")] + self.CLEAN[1:],
        }
        for reason, rows in cases.items():
            self.assertEqual(self._reexport(rows)["reason"], reason)
        self.assertEqual(self._reexport(self.CLEAN, d=date(2026, 10, 9))["reason"], "legacy_missing")
        self.assertEqual(_channel_rows("coupang_wing"), [])

    def test_date_must_be_unique(self) -> None:
        client = TestClient(main.app)
        self._upload(client, self.CLEAN)
        self._upload(client, self.CLEAN, d=date(2026, 10, 6))
        cs.create_tables_for_tests(engine)
        self.assertEqual(self._reexport(self.CLEAN)["reason"], "date_not_unique")
        self.assertEqual(_channel_rows("coupang_wing"), [])

    def test_conflict_with_exact_source_and_no_overwrite(self) -> None:
        client = TestClient(main.app)
        self._upload(client, self.CLEAN)
        cs.create_tables_for_tests(engine)
        self._upload(client, [dict(self.CLEAN[0], method="로켓그로스", amount=1)], d=date(2026, 10, 7))
        self.assertEqual(self._reexport(self.CLEAN)["reason"], "sales_method_conflict_with_exact_source")
        self.assertEqual(_channel_rows("coupang_wing"), [])

        self._upload(client, self.CLEAN)
        exact_rows = self._stable()
        self.assertEqual(self._reexport(self.CLEAN)["reason"], "exact_source_rows_exist")
        self.assertEqual(self._stable(), exact_rows)


class ErpApiTest(ChannelSplitBase):
    TOKEN = "local-test-erp-token"

    def setUp(self) -> None:
        super().setUp()
        self._env = patch.dict(os.environ, {cs.ERP_TOKEN_ENV: self.TOKEN})
        self._env.start()
        self.client = TestClient(main.app)

    def tearDown(self) -> None:
        self._env.stop()
        super().tearDown()

    def _get(self, path: str, headers: dict | None = None):
        return self.client.get(path, headers=headers if headers is not None else {cs.ERP_TOKEN_HEADER: self.TOKEN})

    def _seed(self) -> None:
        self._seed_naver_raw()
        cs.create_tables_for_tests(engine)
        main._channel_split_capture_commerce_details([_naver_item("PO1", "TODAY"), _naver_item("PO3", "NORMAL")],
                                                     [{"product_order_id": "PO1"}, {"product_order_id": "PO3"}])
        main._aggregate_product_sales_daily_from_commerce_raw(target_date=D, source="commerce_orders")

    def test_schema_absent_returns_503(self) -> None:
        r = self._get(f"/erp/v1/channel-sku-sales?date_from={D}&date_to={D}")
        self.assertEqual(r.status_code, 503)
        self.assertIn("channel_split_schema_not_applied", r.text)

    def test_rows_flags_and_hash(self) -> None:
        self._seed()
        r = self._get(f"/erp/v1/channel-sku-sales?date_from={D}&date_to={D}")
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertTrue(body["rows"])
        self.assertIn("다시 차감하지 않는다", body["usage_policy"]["coupang_amount"])
        self.assertIn("확정 순매출이 아니며", body["usage_policy"]["naver_amount"])
        self.assertEqual({x["amount_basis"] for x in body["rows"]}, {"payment_amount"})
        for row in body["rows"]:
            self.assertFalse(row["erp_auto_post_eligible"])
            self.assertEqual(row["usage_level"], "ANALYSIS_ONLY")
            self.assertEqual(row["completeness_status"], "REFUND_NOT_COLLECTED")
            self.assertIsNone(row["refund_amount"])
            self.assertIn("REFUND_NOT_COLLECTED", row["not_eligible_reasons"])
        blob = r.text
        for pii in ("홍길동", "010-", "서울"):
            self.assertNotIn(pii, blob)

        first = {x["row_key"]: x["row_hash"] for x in body["rows"]}
        with SessionLocal() as s:
            s.execute(cs.channel_daily_table.update().values(computed_at=datetime(2030, 1, 1, tzinfo=timezone.utc)))
            s.commit()
        again = {x["row_key"]: x["row_hash"] for x in self._get(f"/erp/v1/channel-sku-sales?date_from={D}&date_to={D}").json()["rows"]}
        self.assertEqual(first, again)

        groups = {x["channel_code"]: x["channel_group"] for x in body["rows"]}
        self.assertEqual(groups.get("SS_TODAY"), "SS_GENERAL")
        self.assertEqual(groups.get("SS_NORMAL"), "SS_GENERAL")
        self.assertEqual(groups.get("SS_UNCONFIRMED"), "UNCLASSIFIED")
        general = self._get(f"/erp/v1/channel-sku-sales?date_from={D}&date_to={D}&channel_group=SS_GENERAL").json()["rows"]
        self.assertEqual({x["channel_code"] for x in general}, {"SS_TODAY", "SS_NORMAL"})
        unclassified = self._get(f"/erp/v1/channel-sku-sales?date_from={D}&date_to={D}&channel_group=UNCLASSIFIED").json()["rows"]
        self.assertEqual({x["channel_code"] for x in unclassified}, {"SS_UNCONFIRMED"})
        self.assertTrue(all("CHANNEL_GROUP_UNCLASSIFIED" in x["not_eligible_reasons"] for x in unclassified))

        confirmed_only = self._get(f"/erp/v1/channel-sku-sales?date_from={D}&date_to={D}&include_unconfirmed=false").json()["rows"]
        self.assertTrue(all(x["classification_status"] == "CONFIRMED" for x in confirmed_only))

    def test_sales_check_equation(self) -> None:
        self._seed()
        r = self._get(f"/erp/v1/channel-sales-check?date_from={D}&date_to={D}")
        self.assertEqual(r.status_code, 200, r.text)
        row = [x for x in r.json()["rows"] if x["source"] == "commerce_orders"][0]
        self.assertEqual(row["status"], "MATCH")
        for f in ("order_count", "quantity", "amount"):
            self.assertAlmostEqual(row["parent_total"][f], row["confirmed"][f] + row["other_code"][f] + row["unconfirmed"][f])
        self.assertEqual(row["confirmed"]["order_count"], 2)
        self.assertEqual(row["unconfirmed"]["order_count"], 3)
        self.assertEqual(row["channel_groups"]["SS_GENERAL"]["order_count"], 2)
        self.assertEqual(sum(g["order_count"] for g in row["channel_groups"].values()), row["parent_total"]["order_count"])

    def test_limits(self) -> None:
        cs.create_tables_for_tests(engine)
        self.assertEqual(self._get("/erp/v1/channel-sku-sales?date_from=2026-10-01&date_to=2026-11-01").status_code, 400)
        self.assertEqual(self._get(f"/erp/v1/channel-sku-sales?date_from={D}&date_to={D}&limit=5001").status_code, 422)
        self.assertEqual(self.client.post(f"/erp/v1/channel-sku-sales?date_from={D}&date_to={D}",
                                          headers={cs.ERP_TOKEN_HEADER: self.TOKEN}).status_code, 405)
        cs.reset_rate_limit()
        codes = [self._get("/erp/v1/channel-codes").status_code for _ in range(cs.ERP_RATE_PER_MIN + 1)]
        self.assertEqual(codes[:-1], [200] * cs.ERP_RATE_PER_MIN)
        self.assertEqual(codes[-1], 429)

    def test_token_rules_in_route(self) -> None:
        cs.create_tables_for_tests(engine)
        self.assertEqual(self._get("/erp/v1/channel-codes", {cs.ERP_TOKEN_HEADER: "wrong"}).status_code, 401)
        self.assertEqual(self._get("/erp/v1/channel-codes", {"x-analytics-collector-token": "anything"}).status_code, 403)
        with patch.dict(os.environ, {cs.ERP_TOKEN_ENV: ""}):
            self.assertEqual(self._get("/erp/v1/channel-codes").status_code, 503)

    def test_token_rules_in_middleware(self) -> None:
        cs.create_tables_for_tests(engine)
        with patch.object(main, "is_firebase_auth_required", return_value=True), \
                patch.object(main, "get_firebase_project_id", return_value="test-project"), \
                patch.object(main, "_valid_collector_worker_token", return_value=True):
            self.assertEqual(self._get("/erp/v1/channel-codes").status_code, 200)
            self.assertEqual(self._get("/sales/integrated-dashboard").status_code, 401)
            self.assertEqual(self._get("/erp/v1/channel-codes", {"x-analytics-collector-token": "c"}).status_code, 403)
            self.assertEqual(self._get("/erp/v1/channel-codes", {cs.ERP_TOKEN_HEADER: "wrong"}).status_code, 401)
            with patch.dict(os.environ, {cs.ERP_TOKEN_ENV: ""}):
                self.assertEqual(self._get("/erp/v1/channel-codes").status_code, 503)

    def test_middleware_decision_unit(self) -> None:
        h = {cs.ERP_TOKEN_HEADER: self.TOKEN}
        self.assertEqual(cs.erp_middleware_decision("GET", "/erp/v1/channel-codes", h), "allow")
        self.assertEqual(cs.erp_middleware_decision("POST", "/erp/v1/channel-codes", h), "deny_scope")
        self.assertEqual(cs.erp_middleware_decision("GET", "/sales/import/coupang-wing", h), "deny_scope")
        self.assertEqual(cs.erp_middleware_decision("GET", "/erp/v10", h), "deny_scope")
        self.assertEqual(cs.erp_middleware_decision("GET", "/erp/v1/x", {"X-ERP2-Collector-Token": "c"}), "deny_collector")
        self.assertEqual(cs.erp_middleware_decision("GET", "/sales/x", {"x-erp2-collector-token": "c"}), "pass")


class LegacyHelperTest(ChannelSplitBase):
    def test_in_session_replace_does_not_commit(self) -> None:
        with SessionLocal() as s:
            replace_naver_commerce_product_sales_daily_in_session(s, target_date=D, records=[{"product_id": 1, "quantity": 1}], source="x")
            s.rollback()
        self.assertEqual(_legacy_rows("x"), [])


class MigrationSqlTest(unittest.TestCase):
    def test_sql_matches_table_definitions(self) -> None:
        import channel_split_migration as m

        stmts = m.statements(m.FORWARD_SQL)
        for t in cs.CHANNEL_SPLIT_TABLES:
            create = [x for x in stmts if x.startswith(f"CREATE TABLE IF NOT EXISTS {t.name} ")][0]
            for c in t.columns:
                self.assertRegex(create, rf"\n\s+{c.name} ", f"{t.name}.{c.name}")
            for idx in t.indexes:
                self.assertTrue(any(idx.name in x for x in stmts), idx.name)
        drops = m.statements(m.ROLLBACK_SQL)
        for t in cs.CHANNEL_SPLIT_TABLES:
            self.assertIn(f"DROP TABLE IF EXISTS {t.name}", drops)
        self.assertFalse(any("ALTER TABLE" in x or "naver_commerce_product_sales_daily" in x for x in stmts + drops))

    def test_rollback_guard_runs_before_any_drop_and_covers_every_table(self) -> None:
        import channel_split_migration as m

        stmts = m.statements(m.ROLLBACK_SQL)
        guard = [i for i, x in enumerate(stmts) if x.startswith("DO $$")]
        first_drop = min(i for i, x in enumerate(stmts) if x.startswith("DROP TABLE"))
        self.assertEqual(len(guard), 1)
        self.assertLess(guard[0], first_drop)
        body = stmts[guard[0]]
        self.assertTrue(body.endswith("$$"))
        self.assertIn(m.ROLLBACK_BLOCKED, body)
        self.assertIn("ACCESS EXCLUSIVE", body)
        for t in cs.CHANNEL_SPLIT_TABLES:
            self.assertIn(f"'{t.name}'", body)

    def test_statement_split_keeps_dollar_bodies_whole(self) -> None:
        import channel_split_migration as m

        self.assertEqual(m.statements("SET a = 1;\nDO $$ BEGIN x; y; END $$;\nDROP TABLE t;"),
                         ["SET a = 1", "DO $$ BEGIN x; y; END $$", "DROP TABLE t"])

    def test_init_db_never_creates_channel_tables(self) -> None:
        _drop_channel_tables()
        init_db()
        self.assertFalse(cs.schema_ready(engine))


if __name__ == "__main__":
    unittest.main()
