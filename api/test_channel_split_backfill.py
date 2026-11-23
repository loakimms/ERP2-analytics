import hashlib
import io
import json
import os
import shutil
import tarfile
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import channel_split_backfill as bf
import channel_split_wing_package as pkg
import main
import sales_channel_split as cs
from db import NaverCommerceProductOrderRaw, NaverCommerceProductSalesDaily, SessionLocal, engine
from online_sales_import import parse_coupang_wing_metrics_xlsx
from test_sales_channel_split import ChannelSplitBase, _channel_rows, _legacy_rows, _naver_item, _wing_xlsx

D1, D2, D3 = date(2026, 10, 5), date(2026, 10, 6), date(2026, 10, 7)
SMALL = {"date_from": "2026-10-05", "date_to": "2026-10-07", "count": 3, "evidence": {"EXACT_SOURCE_MATCH": 1, "REEXPORT_METRICS_MATCH": 2}}
ROWS = {
    D1: [{"opt": 301, "amount": 10000, "orders": 2, "qty": 3, "method": "판매자배송", "cancel_qty": 1, "cancel_amount": 2000},
         {"opt": 302, "amount": 5000, "orders": 1, "qty": 1, "method": "로켓그로스"}],
    D2: [{"opt": 301, "amount": 4000, "orders": 1, "qty": 1, "method": "판매자배송"},
         {"opt": 303, "amount": 7000, "orders": 1, "qty": 2, "method": "로켓그로스"}],
    D3: [{"opt": 302, "amount": 9000, "orders": 2, "qty": 2, "method": "로켓그로스"}],
}


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


class _TmpMixin:
    def _tmp(self) -> Path:
        d = Path(tempfile.mkdtemp(prefix="cs_pkg_"))
        self.addCleanup(shutil.rmtree, d, True)
        return d

    def _source(self, files: dict[date, bytes], evidence: dict[date, str]) -> tuple[Path, Path]:
        root = self._tmp()
        (root / "raw").mkdir()
        entries = []
        for d, raw in files.items():
            (root / "raw" / f"w_{d}.xlsx").write_bytes(raw)
            entries.append({"date": d.isoformat(), "archive_file": f"raw/w_{d}.xlsx", "sha256": _sha(raw), "recovery_evidence": evidence[d],
                            "trace": "SHA_TRACE" if evidence[d] == cs.EVIDENCE_EXACT_SOURCE else "CONTENT_TRACE"})
        man = root / "source_manifest.json"
        man.write_text(json.dumps({"files": entries}), encoding="utf-8")
        return man, root

    def _package(self, files: dict[date, bytes], evidence: dict[date, str]) -> tuple[Path, dict]:
        man, root = self._source(files, evidence)
        out = self._tmp()
        built = pkg.build(man, root, out)
        self.assertTrue(built["ok"], built)
        dest = self._tmp() / "dest"
        v = pkg.verify_tar(out / f"{pkg.PACKAGE_NAME}.tar", expect_tar_sha=built["tar_sha256"], dest=dest, expect_package_sha=built["package_sha256"])
        self.assertTrue(v["ok"], v)
        return dest / pkg.PACKAGE_NAME, built


@patch.object(pkg, "EXPECTED", SMALL)
class WingPackageTest(_TmpMixin, unittest.TestCase):
    EV = {D1: cs.EVIDENCE_EXACT_SOURCE, D2: cs.EVIDENCE_REEXPORT_METRICS, D3: cs.EVIDENCE_REEXPORT_METRICS}

    def _files(self) -> dict[date, bytes]:
        return {d: _wing_xlsx(r) for d, r in ROWS.items()}

    def test_round_trip_is_reproducible_and_source_untouched(self) -> None:
        files = self._files()
        man, root = self._source(files, self.EV)
        before = {p.name: _sha(p.read_bytes()) for p in (root / "raw").iterdir()}
        a, b = self._tmp(), self._tmp()
        ra, rb = pkg.build(man, root, a), pkg.build(man, root, b)
        self.assertTrue(ra["ok"], ra)
        self.assertEqual((ra["tar_sha256"], ra["package_sha256"]), (rb["tar_sha256"], rb["package_sha256"]))
        self.assertEqual({p.name: _sha(p.read_bytes()) for p in (root / "raw").iterdir()}, before)
        self.assertEqual(pkg.build(man, root, a)["status"], "HOLD_OUTPUT_EXISTS")

        dest = self._tmp() / "d"
        v = pkg.verify_tar(a / f"{pkg.PACKAGE_NAME}.tar", expect_tar_sha=ra["tar_sha256"], dest=dest, expect_package_sha=ra["package_sha256"])
        self.assertTrue(v["ok"], v)
        self.assertEqual(v["checks"]["evidence"], SMALL["evidence"])
        if os.name == "posix":
            self.assertEqual(v["checks"]["writable_paths"], 0)
        again = pkg.verify_tar(a / f"{pkg.PACKAGE_NAME}.tar", expect_tar_sha=ra["tar_sha256"], dest=dest, expect_package_sha=ra["package_sha256"])
        self.assertEqual(again["status"], "HOLD_DEST_NOT_EMPTY")

    def test_build_refuses_changed_source_or_wrong_coverage(self) -> None:
        files = self._files()
        man, root = self._source(files, self.EV)
        (root / "raw" / f"w_{D2}.xlsx").write_bytes(b"changed")
        out = self._tmp()
        r = pkg.build(man, root, out)
        self.assertEqual(r["status"], "HOLD_PACKAGE_BUILD")
        self.assertFalse((out / pkg.PACKAGE_NAME).exists())

        man2, root2 = self._source({D1: files[D1], D2: files[D2]}, self.EV)
        self.assertEqual(pkg.build(man2, root2, self._tmp())["checks"]["missing_dates"], 1)
        man3, root3 = self._source({D1: files[D1], D2: files[D2], D3: files[D2]}, self.EV)
        self.assertEqual(pkg.build(man3, root3, self._tmp())["checks"]["duplicate_sha256"], 1)

    def test_receiver_rejects_tampering(self) -> None:
        files = self._files()
        man, root = self._source(files, self.EV)
        out = self._tmp()
        built = pkg.build(man, root, out)
        tar = out / f"{pkg.PACKAGE_NAME}.tar"
        self.assertEqual(pkg.verify_tar(tar, expect_tar_sha="0" * 64, dest=self._tmp() / "x", expect_package_sha=built["package_sha256"])["status"],
                         "HOLD_TAR_SHA256_MISMATCH")

        evil = self._tmp() / "evil.tar"
        with tarfile.open(evil, "w") as t:
            ti = tarfile.TarInfo(f"{pkg.PACKAGE_NAME}/../outside.txt")
            ti.size = 1
            t.addfile(ti, io.BytesIO(b"x"))
        self.assertEqual(pkg.verify_tar(evil, expect_tar_sha=_sha(evil.read_bytes()), dest=self._tmp() / "e", expect_package_sha="x")["status"],
                         "HOLD_TAR_UNSAFE_MEMBERS")

        dest = self._tmp() / "d"
        pkg.verify_tar(tar, expect_tar_sha=built["tar_sha256"], dest=dest, expect_package_sha=built["package_sha256"])
        p = dest / pkg.PACKAGE_NAME
        f = p / pkg.FILES_DIR / f"wing_{D3}.xlsx"
        os.chmod(f.parent, 0o755)
        os.chmod(f, 0o644)
        f.write_bytes(b"tampered")
        (p / pkg.FILES_DIR / "extra.xlsx").write_bytes(b"x")
        r = pkg.verify_extracted(p, expect_package_sha=built["package_sha256"])
        self.assertFalse(r["ok"])
        self.assertEqual((r["checks"]["file_sha256_mismatch"], r["checks"]["extra_files"]), (1, 1))
        self.assertEqual(pkg.verify_extracted(p, expect_package_sha="0" * 64)["status"], "HOLD_MANIFEST_SHA256_MISMATCH")


@patch.object(pkg, "EXPECTED", SMALL)
class CoupangRunnerTest(_TmpMixin, ChannelSplitBase):
    def _upload(self, client: TestClient, raw: bytes, d: date) -> str:
        r = client.post("/sales/import/coupang-wing", data={"date_from": d.isoformat(), "date_to": d.isoformat()},
                        files={"file": ("wing.xlsx", raw, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["file_sha256"]

    def _seed(self) -> dict[date, bytes]:
        client = TestClient(main.app)
        files = {}
        for d, rows in ROWS.items():
            original = _wing_xlsx(rows)
            self._upload(client, original, d)
            files[d] = original if d == D1 else _wing_xlsx([dict(r, option_name="재다운로드") for r in rows])
        cs.create_tables_for_tests(engine)
        return files

    def _run(self, package: Path, built: dict, **kw) -> dict:
        return bf.run_coupang_backfill(SessionLocal, legacy_model=NaverCommerceProductSalesDaily, package_dir=package,
                                       expect_package_sha=built["package_sha256"], parse=parse_coupang_wing_metrics_xlsx, log=lambda _m: None, **kw)

    def _stable(self) -> list:
        return sorted(sorted((k, str(v)) for k, v in r.items() if k != "computed_at") for d in ROWS for r in _channel_rows("coupang_wing", d))

    def _legacy(self) -> list:
        return [_legacy_rows("coupang_wing", d) for d in ROWS]

    def test_exact_first_then_reexport_and_rerun_identical(self) -> None:
        files = self._seed()
        legacy0 = self._legacy()
        package, built = self._package(files, WingPackageTest.EV)

        dry = self._run(package, built)
        self.assertEqual(dry["status"], "DRY_RUN_READY", dry)
        self.assertEqual(self._stable(), [])

        r1 = self._run(package, built, apply=True)
        self.assertEqual(r1["status"], "PASS", r1)
        self.assertEqual(r1["ok_by_evidence"], {cs.EVIDENCE_EXACT_SOURCE: 1, cs.EVIDENCE_REEXPORT_METRICS: 2})
        self.assertEqual(r1["processed"], "0003/0003")
        self.assertTrue(r1["legacy_unchanged"])
        first = self._stable()
        self.assertEqual({r["source_evidence"] for r in _channel_rows("coupang_wing", D1)}, {cs.EVIDENCE_EXACT_SOURCE})
        self.assertEqual({r["source_evidence"] for r in _channel_rows("coupang_wing", D3)}, {cs.EVIDENCE_REEXPORT_METRICS})

        r2 = self._run(package, built, apply=True)
        self.assertEqual(r2["status"], "PASS", r2)
        self.assertEqual(self._stable(), first)
        self.assertEqual(self._legacy(), legacy0)
        self.assertNotIn("product_name", json.dumps(r2, ensure_ascii=False, default=str))

    def test_exact_hold_blocks_reexport_phase(self) -> None:
        files = self._seed()
        files[D1] = _wing_xlsx([dict(r, option_name="다른 파일") for r in ROWS[D1]])
        package, built = self._package(files, WingPackageTest.EV)
        self.assertEqual(self._run(package, built)["plan_hold"], [{"date": D1.isoformat(), "evidence": cs.EVIDENCE_EXACT_SOURCE,
                                                                   "state": "manifest_exact_but_fingerprint_differs"}])
        r = self._run(package, built, apply=True)
        self.assertEqual(r["status"], "HOLD_REEXPORT_PHASE_NOT_STARTED_EXACT_PHASE_HELD")
        self.assertEqual(r["held"], [{"date": D1.isoformat(), "reason": "manifest_exact_but_fingerprint_differs"}])
        self.assertEqual(self._stable(), [])

    def test_reexport_only_run_needs_stored_exact_rows(self) -> None:
        files = self._seed()
        package, built = self._package(files, WingPackageTest.EV)
        r = self._run(package, built, apply=True, date_from=D2)
        self.assertEqual(r["status"], "HOLD_REEXPORT_PHASE_NOT_STARTED_EXACT_ROWS_MISSING")
        self.assertEqual(self._stable(), [])
        self.assertEqual(self._run(package, built, apply=True, date_to=D1)["status"], "PASS")
        self.assertEqual(self._run(package, built, apply=True, date_from=D2)["status"], "PASS")

    def test_invalid_package_writes_nothing(self) -> None:
        files = self._seed()
        package, built = self._package(files, WingPackageTest.EV)
        r = bf.run_coupang_backfill(SessionLocal, legacy_model=NaverCommerceProductSalesDaily, package_dir=package, expect_package_sha="0" * 64,
                                    parse=parse_coupang_wing_metrics_xlsx, apply=True, log=lambda _m: None)
        self.assertEqual(r["status"], "HOLD_PACKAGE_INVALID")
        self.assertNotIn("manifest", r["package"])
        self.assertEqual(self._stable(), [])


class SmartstoreRunnerTest(ChannelSplitBase):
    ATTR = {"PO1": "TODAY", "PO2": "ARRIVAL_GUARANTEE", "PO4": "NORMAL", "PO5": "TODAY"}

    def setUp(self) -> None:
        super().setUp()
        self._seed_naver_raw()
        main._aggregate_product_sales_daily_from_commerce_raw(target_date=D1, source="commerce_orders")
        cs.create_tables_for_tests(engine)
        self.calls: list[list[str]] = []

    def _fetch(self, chunk: list[str]) -> list[dict]:
        self.calls.append(list(chunk))
        items = [_naver_item(i, self.ATTR[i], itemNo=f"I{i}") for i in chunk if i in self.ATTR]
        return items + [_naver_item("FOREIGN", "NORMAL")]

    def _run(self, fetch=None, apply=True) -> dict:
        return bf.run_smartstore_backfill(SessionLocal, raw_model=NaverCommerceProductOrderRaw, legacy_model=NaverCommerceProductSalesDaily,
                                          date_from=D1, date_to=D1, fetch=fetch or self._fetch, apply=apply, log=lambda _m: None)

    def _codes(self) -> dict:
        out: dict = {}
        for r in _channel_rows("commerce_orders", D1):
            out[r["channel_code"]] = out.get(r["channel_code"], 0) + r["order_count"]
        return out

    def test_exact_id_link_unreturned_stays_unconfirmed_and_rerun_identical(self) -> None:
        legacy0 = _legacy_rows("commerce_orders", D1)
        dry = self._run(apply=False)
        self.assertEqual((dry["ids_total"], dry["ids_to_request"], dry["calls_needed"]), (5, 5, 1))
        self.assertEqual(self.calls, [])

        r = self._run()
        self.assertEqual(r["status"], "PASS", r)
        self.assertEqual(sorted(self.calls[0]), ["PO1", "PO2", "PO3", "PO4", "PO5"])
        self.assertEqual((r["details"]["details_stored"], r["details"]["ids_not_returned"], r["details"]["foreign_ids_ignored"]), (4, 1, 1))
        self.assertEqual(self._codes(), {"SS_TODAY": 2, "SS_ARRIVAL_GUARANTEE": 1, "SS_NORMAL": 1, "SS_UNCONFIRMED": 1})
        with SessionLocal() as s:
            ids = {x for (x,) in s.execute(cs.order_detail_table.select().with_only_columns(cs.order_detail_table.c.product_order_id)).all()}
        self.assertEqual(ids, {"PO1", "PO2", "PO4", "PO5"})
        self.assertEqual(_legacy_rows("commerce_orders", D1), legacy0)
        self.assertTrue(r["legacy_unchanged"])
        dumped = json.dumps(r, ensure_ascii=False, default=str)
        for secret in ("홍길동", "010-", "PO1", "FOREIGN"):
            self.assertNotIn(secret, dumped)

        first = sorted(sorted((k, str(v)) for k, v in x.items() if k != "computed_at") for x in _channel_rows("commerce_orders", D1))
        self.calls.clear()
        r2 = self._run()
        self.assertEqual(r2["status"], "PASS")
        self.assertEqual(self.calls, [["PO3"]])
        self.assertEqual(sorted(sorted((k, str(v)) for k, v in x.items() if k != "computed_at") for x in _channel_rows("commerce_orders", D1)), first)

    def test_fetch_error_holds_without_retry_then_resumes(self) -> None:
        legacy0 = _legacy_rows("commerce_orders", D1)

        attempts = []

        def failing(chunk):
            attempts.append(list(chunk))
            if len(attempts) == 2:
                raise RuntimeError("status 500")
            return self._fetch(chunk)

        with patch.object(bf, "DETAIL_CHUNK", 2):
            r = self._run(fetch=failing)
            self.assertEqual(r["status"], "HOLD_DETAIL_FETCH_FAILED")
            self.assertEqual(r["details"]["chunks_done"], "0001/0003")
            self.assertEqual(len(attempts), 2)
            self.assertEqual(_channel_rows("commerce_orders", D1), [])
            self.assertEqual(_legacy_rows("commerce_orders", D1), legacy0)
            self.calls.clear()
            r2 = self._run()
        self.assertEqual(r2["status"], "PASS")
        self.assertEqual(sorted(x for c in self.calls for x in c), ["PO3", "PO4", "PO5"])

    def test_date_whose_raw_differs_from_legacy_is_held(self) -> None:
        with SessionLocal() as s:
            s.query(NaverCommerceProductOrderRaw).filter_by(product_order_id="PO4").update({"quantity": 7})
            s.commit()
        r = self._run()
        self.assertEqual(r["status"], "HOLD_DATES")
        self.assertEqual(r["channels"]["held"], [{"date": D1.isoformat(), "reason": "legacy_raw_mismatch"}])
        self.assertEqual(_channel_rows("commerce_orders", D1), [])
        self.assertTrue(r["legacy_unchanged"])


if __name__ == "__main__":
    unittest.main()
