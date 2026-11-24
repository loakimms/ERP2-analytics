"""Channel split backfill runners (Coupang Wing 387-day package, Smartstore delivery attribute).

Both runners write only `sales_channel_sku_daily` / `naver_commerce_product_order_detail`; the legacy daily table is
read for comparison and fingerprinted before and after. Dry run (default) writes nothing. --apply needs --expect-host
and an isolated target (ANALYTICS_ENVIRONMENT=ISOLATED_TEST, database *_isolated_test) unless
CHANNEL_SPLIT_BACKFILL_APPROVAL_ID names a separately approved operational run. Reports carry counts, dates and
reasons only (no product names, order ids or response bodies).

  python channel_split_backfill.py coupang --expect-host <host> --package <dir> --expect-package-sha <sha256>
      [--reconcile-package <dir> --expect-reconcile-sha <sha256>] [--apply]
  python channel_split_backfill.py smartstore --expect-host <host> --date-from 2025-11-01 --date-to 2026-11-22 [--apply]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from datetime import date
from pathlib import Path
from typing import Any, Callable, Iterable

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

import channel_split_coupang_reconcile as recon
import channel_split_wing_package as pkg
import sales_channel_split as cs

APPROVAL_ENV = "CHANNEL_SPLIT_BACKFILL_APPROVAL_ID"
DETAIL_CHUNK = 300


def _progress(log: Callable[[str], None], label: str, done: int, total: int) -> None:
    log(f"PROGRESS {label} {done:04d}/{total:04d}")


def legacy_fingerprint(session_factory: Callable[[], Session], legacy_model: Any, source: str, date_from: date, date_to: date) -> dict:
    m = legacy_model
    cols = [c.name for c in m.__table__.columns]
    h = hashlib.sha256()
    n = 0
    with session_factory() as s:
        rows = s.query(m).filter(m.source == source, m.date >= date_from, m.date <= date_to).order_by(m.date, m.product_id).all()
        for r in rows:
            h.update(json.dumps([getattr(r, c) for c in cols], ensure_ascii=False, default=str).encode("utf-8"))
            n += 1
    return {"rows": n, "sha256": h.hexdigest()}


# --------------------------------------------------------------------------------------------- Coupang package
def _legacy_rows(s: Session, legacy_model: Any, d: date) -> list[dict]:
    m = legacy_model
    cols = [c.name for c in m.__table__.columns]
    return [{c: getattr(r, c) for c in cols} for r in s.query(m).filter(m.date == d, m.source == cs.COUPANG_SOURCE).all()]


def plan_coupang(session_factory: Callable[[], Session], legacy_model: Any, entries: list[dict], reconcile: dict | None = None) -> list[dict]:
    """Per date: the path the manifest names and whether the stored fingerprint agrees with it."""
    out = []
    reconcile = reconcile or {}
    with session_factory() as s:
        for e in entries:
            stored = {str(r.get("source_file_sha256") or "") for r in _legacy_rows(s, legacy_model, date.fromisoformat(e["date"]))}
            if e["date"] in reconcile:
                rec = reconcile[e["date"]]
                state = "legacy_missing" if not stored else ("ready" if stored == {rec["nas_stored_sha256"]} else "nas_snapshot_changed")
                out.append({"date": e["date"], "evidence": rec["tier"], "state": state})
                continue
            if not stored:
                state = "legacy_missing"
            elif e["recovery_evidence"] == cs.EVIDENCE_EXACT_SOURCE:
                state = "ready" if stored == {e["sha256"]} else "manifest_exact_but_fingerprint_differs"
            else:
                state = "ready" if e["sha256"] not in stored else "manifest_reexport_but_fingerprint_equal"
            out.append({"date": e["date"], "evidence": e["recovery_evidence"], "state": state})
    return out


def _exact_dates_missing(session_factory: Callable[[], Session], entries: list[dict], reconcile: dict | None = None) -> int:
    """The re-download conflict check compares against stored exact-source rows, so all of them must be present.
    A reconciled date counts only with rows of its own tier."""
    t = cs.channel_daily_table
    reconcile = reconcile or {}
    want = {e["date"] for e in entries if e["recovery_evidence"] == cs.EVIDENCE_EXACT_SOURCE and e["date"] not in reconcile}
    with session_factory() as s:
        have = {d.isoformat() for (d,) in s.execute(select(t.c.date).where(and_(
            t.c.source == cs.COUPANG_SOURCE, t.c.source_evidence == cs.EVIDENCE_EXACT_SOURCE)).distinct()).all()}
        tiered = {(d.isoformat(), ev) for d, ev in s.execute(select(t.c.date, t.c.source_evidence).where(
            t.c.source == cs.COUPANG_SOURCE).distinct()).all()}
    missing_reconciled = sum(1 for d, rec in reconcile.items() if (d, rec["tier"]) not in tiered)
    return len(want - have) + missing_reconciled


def run_coupang_backfill(
    session_factory: Callable[[], Session],
    *,
    legacy_model: Any,
    package_dir: Path,
    expect_package_sha: str,
    parse: Callable[..., dict],
    date_from: date | None = None,
    date_to: date | None = None,
    apply: bool = False,
    log: Callable[[str], None] = print,
    reconcile_dir: Path | None = None,
    expect_reconcile_sha: str | None = None,
) -> dict:
    """EXACT_SOURCE_MATCH days first, then the Owner-approved reconciliation dates (only with a verified reconciliation
    package), REEXPORT_METRICS_MATCH days only when every earlier day succeeded. A failed check holds that date (nothing
    written for it); an unexpected error stops the run."""
    check = pkg.verify_extracted(package_dir, expect_package_sha=expect_package_sha)
    manifest = check.pop("manifest", None)
    if not check["ok"]:
        return {"ok": False, "status": "HOLD_PACKAGE_INVALID", "package": check}
    reconcile: dict = {}
    methods: dict = {}
    methods_sha = ""
    rcheck: dict = {}
    if reconcile_dir is not None:
        rcheck = recon.verify_extracted(reconcile_dir, expect_package_sha=expect_reconcile_sha or "")
        rman = rcheck.pop("manifest", None)
        if not rcheck["ok"]:
            return {"ok": False, "status": "HOLD_RECONCILE_PACKAGE_INVALID", "reconcile": rcheck}
        exact_in_package = {e["date"] for e in manifest["entries"] if e["recovery_evidence"] == cs.EVIDENCE_EXACT_SOURCE}
        reconcile = {e["date"]: e for e in rman["dates"]}
        if set(reconcile) - exact_in_package:
            return {"ok": False, "status": "HOLD_RECONCILE_DATE_NOT_EXACT_IN_PACKAGE"}
        mm = recon.option_methods(reconcile_dir, rman, parse)
        if mm["parse_failed"]:
            return {"ok": False, "status": "HOLD_RECONCILE_METHOD_FILE_PARSE_FAILED", "files": mm["parse_failed"]}
        if mm["conflicts"]:
            return {"ok": False, "status": "HOLD_RECONCILE_METHOD_CONFLICT", "options_in_conflict": len(mm["conflicts"])}
        methods = mm["methods"]
        methods_sha = hashlib.sha256(json.dumps(sorted([k, *v] for k, v in methods.items()), ensure_ascii=False).encode("utf-8")).hexdigest()
    entries = [e for e in manifest["entries"]
               if (date_from is None or e["date"] >= date_from.isoformat()) and (date_to is None or e["date"] <= date_to.isoformat())]
    if not entries:
        return {"ok": False, "status": "HOLD_NO_DATES_SELECTED"}
    lo, hi = date.fromisoformat(min(e["date"] for e in entries)), date.fromisoformat(max(e["date"] for e in entries))
    before = legacy_fingerprint(session_factory, legacy_model, cs.COUPANG_SOURCE, lo, hi)
    plan = plan_coupang(session_factory, legacy_model, entries, reconcile)
    plan_hold = [p for p in plan if p["state"] != "ready"]
    evidence_of = {e["date"]: reconcile[e["date"]]["tier"] if e["date"] in reconcile else e["recovery_evidence"] for e in entries}
    report: dict = {
        "mode": "apply" if apply else "dry_run",
        "package_sha256": check["package_sha256"],
        "dates_selected": len(entries),
        "evidence_selected": {k: sum(1 for e in entries if e["recovery_evidence"] == k) for k in (cs.EVIDENCE_EXACT_SOURCE, cs.EVIDENCE_REEXPORT_METRICS)},
        "plan_hold": plan_hold,
        "legacy_before": before,
    }
    if reconcile:
        report["reconcile_package_sha256"] = rcheck["package_sha256"]
        report["reconcile_selected"] = {d: reconcile[d]["tier"] for d in sorted(reconcile) if d in evidence_of}
        report["option_methods"] = {"options": len(methods), "sha256": methods_sha}
    if not apply:
        report.update(ok=not plan_hold, status="DRY_RUN_READY" if not plan_hold else "DRY_RUN_HOLD")
        return report

    results: list[dict] = []
    done = 0
    total = len(entries)

    def one(e: dict, fn: Callable[[date, list[dict], str], dict]) -> dict:
        d = date.fromisoformat(e["date"])
        raw = (package_dir / e["file"]).read_bytes()
        sha = hashlib.sha256(raw).hexdigest()
        if sha != e["sha256"]:
            return {"date": e["date"], "ok": False, "reason": "package_file_changed"}
        parsed = parse(raw, target_date=d)
        if not parsed.get("ok"):
            return {"date": e["date"], "ok": False, "reason": "parse_failed"}
        out = fn(d, parsed["rows"], sha)
        return {"date": e["date"], "ok": bool(out.get("ok")), "reason": out.get("reason"), "channel_rows": out.get("channel_rows", 0),
                "evidence": out.get("evidence")}

    def exact(d: date, rows: list[dict], sha: str) -> dict:
        with session_factory() as s:
            legacy = _legacy_rows(s, legacy_model, d)
        if {str(r.get("source_file_sha256") or "") for r in legacy} != {sha}:
            return {"ok": False, "reason": "manifest_exact_but_fingerprint_differs"}
        return cs.backfill_coupang_channel_rows(session_factory, target_date=d, records=rows, file_sha256=sha, legacy_rows=legacy)

    def reexport(d: date, rows: list[dict], sha: str) -> dict:
        return cs.backfill_coupang_reexport_rows(session_factory, target_date=d, records=rows, file_sha256=sha, legacy_model=legacy_model)

    def reconciled(e: dict) -> dict:
        out = recon.run_reconcile_date(session_factory, entry=reconcile[e["date"]], root=Path(reconcile_dir), methods=methods,
                                    methods_sha=methods_sha, parse=parse, legacy_model=legacy_model)
        return {"date": e["date"], "ok": bool(out.get("ok")), "reason": out.get("reason"), "channel_rows": out.get("channel_rows", 0),
                "evidence": out.get("evidence")}

    phases = (("exact", lambda x: x["recovery_evidence"] == cs.EVIDENCE_EXACT_SOURCE and x["date"] not in reconcile, exact),
              ("reconcile", lambda x: x["date"] in reconcile, None),
              ("reexport", lambda x: x["recovery_evidence"] == cs.EVIDENCE_REEXPORT_METRICS, reexport))
    stopped = None
    for phase, pick, fn in phases:
        if stopped:
            break
        if phase == "reconcile" and reconcile:
            if any(not r["ok"] for r in results):
                stopped = "HOLD_RECONCILE_PHASE_NOT_STARTED_EXACT_PHASE_HELD"
                break
            if _exact_dates_missing(session_factory, [x for x in manifest["entries"] if x["date"] not in reconcile]):
                stopped = "HOLD_RECONCILE_PHASE_NOT_STARTED_EXACT_ROWS_MISSING"
                break
        if phase == "reexport":
            if any(not r["ok"] for r in results):
                stopped = "HOLD_REEXPORT_PHASE_NOT_STARTED_EXACT_PHASE_HELD"
                break
            if _exact_dates_missing(session_factory, manifest["entries"], reconcile):
                stopped = "HOLD_REEXPORT_PHASE_NOT_STARTED_EXACT_ROWS_MISSING"
                break
        for e in sorted((x for x in entries if pick(x)), key=lambda x: x["date"]):
            try:
                results.append(reconciled(e) if phase == "reconcile" else one(e, fn))
            except Exception as ex:
                results.append({"date": e["date"], "ok": False, "reason": "error:" + type(ex).__name__})
                stopped = "HOLD_RUN_STOPPED_ON_ERROR"
                break
            done += 1
            if done % 25 == 0 or done == total:
                _progress(log, "coupang", done, total)

    after = legacy_fingerprint(session_factory, legacy_model, cs.COUPANG_SOURCE, lo, hi)
    held = [{"date": r["date"], "reason": r["reason"]} for r in results if not r["ok"]]
    report.update(
        processed=f"{len(results):04d}/{total:04d}",
        ok_by_evidence={k: sum(1 for r in results if r["ok"] and r.get("evidence") == k)
                        for k in (cs.EVIDENCE_EXACT_SOURCE, cs.EVIDENCE_REEXPORT_METRICS) + ((cs.EVIDENCE_NAS_ZERO_ROW_DIFF, cs.EVIDENCE_NAS_SNAPSHOT_OPTION) if reconcile else ())},
        channel_rows_written=sum(int(r.get("channel_rows") or 0) for r in results if r["ok"]),
        held=held,
        legacy_after=after,
        legacy_unchanged=after == before,
    )
    if after != before:
        status = "FAIL_LEGACY_CHANGED"
    elif stopped:
        status = stopped
    elif held or len(results) != total:
        status = "HOLD_DATES"
    else:
        status = "PASS"
    report.update(ok=status == "PASS", status=status)
    return report


# ------------------------------------------------------------------------------------------------ Smartstore
def _raw_date_filter(m: Any, lo: date, hi: date):
    return or_(and_(m.payment_date >= lo, m.payment_date <= hi), and_(m.payment_date.is_(None), m.order_date >= lo, m.order_date <= hi))


def _raw_rows_of(s: Session, m: Any, d: date) -> list:
    return s.query(m).filter(or_(m.payment_date == d, and_(m.payment_date.is_(None), m.order_date == d))).all()


def _metrics(rows: Iterable[Any]) -> dict[int, tuple]:
    out: dict[int, list] = {}
    for r in rows:
        g = r.get if isinstance(r, dict) else (lambda k, _r=r: getattr(_r, k, None))
        cur = out.setdefault(int(g("product_id") or 0), [0, 0, 0.0])
        cur[0] += int(g("order_count") or 0)
        cur[1] += int(g("quantity") or 0)
        cur[2] += float(g("amount") or 0)
    return {k: (v[0], v[1], round(v[2], 2)) for k, v in out.items()}


def fetch_smartstore_details(
    session_factory: Callable[[], Session],
    *,
    raw_model: Any,
    date_from: date,
    date_to: date,
    fetch: Callable[[list[str]], list[dict]],
    pause_sec: float = 0.0,
    log: Callable[[str], None] = print,
) -> dict:
    """Ids come from the operational raw rows; only items whose productOrderId was requested in the same call are
    stored (allow-list fields). Ids already stored are not requested again. A failed call stops here (no retry)."""
    m = raw_model
    with session_factory() as s:
        ids = sorted({str(x).strip() for (x,) in s.query(m.product_order_id).filter(_raw_date_filter(m, date_from, date_to), m.product_id > 0).all()} - {""})
        have: set[str] = set()
        t = cs.order_detail_table
        for i in range(0, len(ids), 1000):
            have |= {r for (r,) in s.execute(select(t.c.product_order_id).where(t.c.product_order_id.in_(ids[i:i + 1000]))).all()}
    todo = [x for x in ids if x not in have]
    chunks = [todo[i:i + DETAIL_CHUNK] for i in range(0, len(todo), DETAIL_CHUNK)]
    stored = returned_foreign = 0
    for n, chunk in enumerate(chunks, 1):
        try:
            items = fetch(chunk) or []
        except Exception as ex:
            return {"ok": False, "status": "HOLD_DETAIL_FETCH_FAILED", "error": type(ex).__name__, "chunks_done": f"{n - 1:04d}/{len(chunks):04d}",
                    "ids_total": len(ids), "ids_already_stored": len(have), "details_stored": stored}
        wanted = set(chunk)
        details = cs.extract_commerce_order_details(items, allowed_ids=wanted)
        returned_foreign += len({cs._clean(cs._product_order_of(it).get("productOrderId")) for it in items} - wanted - {""})
        with session_factory() as s:
            cs.upsert_commerce_order_details(s, details)
            s.commit()
        stored += len(details)
        if n % 10 == 0 or n == len(chunks):
            _progress(log, "smartstore_detail", n, len(chunks))
        if pause_sec and n < len(chunks):
            time.sleep(pause_sec)
    return {"ok": True, "status": "DETAILS_DONE", "ids_total": len(ids), "ids_already_stored": len(have), "ids_requested": len(todo),
            "chunks": len(chunks), "details_stored": stored, "ids_not_returned": len(todo) - stored, "foreign_ids_ignored": returned_foreign}


def rebuild_smartstore_channels(
    session_factory: Callable[[], Session],
    *,
    raw_model: Any,
    legacy_model: Any,
    date_from: date,
    date_to: date,
    log: Callable[[str], None] = print,
) -> dict:
    """Channel rows per date from the same raw selection as the legacy aggregation. A date is written only when its
    per-product totals equal the stored legacy rows; the legacy table is never written."""
    m, lm = raw_model, legacy_model
    with session_factory() as s:
        raw_dates = sorted({d for (d,) in s.execute(
            select(func.coalesce(m.payment_date, m.order_date)).where(_raw_date_filter(m, date_from, date_to))).all() if d is not None})
        legacy_dates = sorted({d for (d,) in s.query(lm.date).filter(lm.source == cs.COMMERCE_SOURCE, lm.date >= date_from, lm.date <= date_to).distinct().all()})
    dates = sorted(set(raw_dates) | set(legacy_dates))
    results = []
    t = cs.channel_daily_table
    for n, d in enumerate(dates, 1):
        with session_factory() as s:
            raw = [r for r in _raw_rows_of(s, m, d)]
            legacy = s.query(lm).filter(lm.date == d, lm.source == cs.COMMERCE_SOURCE).all()
            if not raw:
                results.append({"date": d.isoformat(), "ok": False, "reason": "raw_missing"})
                continue
            if not legacy:
                results.append({"date": d.isoformat(), "ok": False, "reason": "legacy_missing"})
                continue
            ids = [cs._clean(getattr(r, "product_order_id", "")) for r in raw]
            details: dict[str, dict] = {}
            for i in range(0, len(ids), 500):
                chunk = [x for x in ids[i:i + 500] if x]
                for row in s.execute(select(cs.order_detail_table).where(cs.order_detail_table.c.product_order_id.in_(chunk))).mappings():
                    details[row["product_order_id"]] = dict(row)
            rows = cs.naver_channel_daily_records(d, raw, details)
            if _metrics(rows) != _metrics(legacy):
                results.append({"date": d.isoformat(), "ok": False, "reason": "legacy_raw_mismatch"})
                continue
            try:
                cs._replace_channel_rows(s, d, cs.COMMERCE_SOURCE, rows)
                s.commit()
            except Exception:
                s.rollback()
                raise
            results.append({"date": d.isoformat(), "ok": True, "channel_rows": len(rows),
                            "unconfirmed_orders": sum(r["order_count"] for r in rows if r["channel_code"] == cs.NAVER_UNCONFIRMED)})
        if n % 25 == 0 or n == len(dates):
            _progress(log, "smartstore_channel", n, len(dates))
    with session_factory() as s:
        codes = {c: int(o or 0) for c, o in s.execute(
            select(t.c.channel_code, func.sum(t.c.order_count)).where(and_(t.c.source == cs.COMMERCE_SOURCE, t.c.date >= date_from, t.c.date <= date_to))
            .group_by(t.c.channel_code)).all()}
    held = [{"date": r["date"], "reason": r["reason"]} for r in results if not r["ok"]]
    return {"dates": len(dates), "written": sum(1 for r in results if r["ok"]), "held": held,
            "channel_rows_written": sum(int(r.get("channel_rows") or 0) for r in results if r["ok"]), "orders_by_channel_code": codes}


def run_smartstore_backfill(
    session_factory: Callable[[], Session],
    *,
    raw_model: Any,
    legacy_model: Any,
    date_from: date,
    date_to: date,
    fetch: Callable[[list[str]], list[dict]] | None,
    apply: bool = False,
    pause_sec: float = 0.0,
    log: Callable[[str], None] = print,
) -> dict:
    before = legacy_fingerprint(session_factory, legacy_model, cs.COMMERCE_SOURCE, date_from, date_to)
    report: dict = {"mode": "apply" if apply else "dry_run", "date_from": date_from.isoformat(), "date_to": date_to.isoformat(), "legacy_before": before}
    if not apply:
        m = raw_model
        with session_factory() as s:
            ids = {str(x).strip() for (x,) in s.query(m.product_order_id).filter(_raw_date_filter(m, date_from, date_to), m.product_id > 0).all()} - {""}
            t = cs.order_detail_table
            have = 0
            idl = sorted(ids)
            for i in range(0, len(idl), 1000):
                have += len(s.execute(select(t.c.product_order_id).where(t.c.product_order_id.in_(idl[i:i + 1000]))).all())
        todo = len(ids) - have
        report.update(ok=True, status="DRY_RUN_READY", ids_total=len(ids), ids_already_stored=have, ids_to_request=todo,
                      calls_needed=(todo + DETAIL_CHUNK - 1) // DETAIL_CHUNK)
        return report
    if fetch is None:
        return {**report, "ok": False, "status": "HOLD_NO_DETAIL_SOURCE"}
    det = fetch_smartstore_details(session_factory, raw_model=raw_model, date_from=date_from, date_to=date_to, fetch=fetch, pause_sec=pause_sec, log=log)
    report["details"] = det
    if not det["ok"]:
        after = legacy_fingerprint(session_factory, legacy_model, cs.COMMERCE_SOURCE, date_from, date_to)
        report.update(ok=False, status=det["status"], legacy_after=after, legacy_unchanged=after == before)
        return report
    ch = rebuild_smartstore_channels(session_factory, raw_model=raw_model, legacy_model=legacy_model, date_from=date_from, date_to=date_to, log=log)
    after = legacy_fingerprint(session_factory, legacy_model, cs.COMMERCE_SOURCE, date_from, date_to)
    report.update(channels=ch, legacy_after=after, legacy_unchanged=after == before)
    status = "FAIL_LEGACY_CHANGED" if after != before else ("HOLD_DATES" if ch["held"] else "PASS")
    report.update(ok=status == "PASS", status=status)
    return report


def naver_detail_fetcher(main_module: Any) -> Callable[[list[str]], list[dict]]:
    """One POST per chunk without retry; any non-200 answer raises so the run holds."""
    token = main_module._naver_commerce_require_access_token()
    path = "/v1/pay-order/seller/product-orders/query"

    def fetch(chunk: list[str]) -> list[dict]:
        sc, j, _err = main_module._naver_commerce_post_json(path=path, access_token=token, body={"productOrderIds": chunk}, timeout_sec=12.0)
        if sc != 200 or not isinstance(j, dict):
            raise RuntimeError(f"naver_detail_status_{sc}")
        return main_module._unwrap_list_from_commerce_response(j)

    return fetch


# ----------------------------------------------------------------------------------------------------- CLI
def _target_guard(expect_host: str) -> tuple[dict, int | None]:
    from urllib.parse import urlparse

    import db

    url = urlparse(db.DATABASE_URL.replace("+psycopg", ""))
    host, dbname = url.hostname, (url.path or "").lstrip("/")
    isolated = os.getenv("ANALYTICS_ENVIRONMENT") == "ISOLATED_TEST" and dbname.endswith("_isolated_test")
    approval = str(os.getenv(APPROVAL_ENV) or "").strip()
    base = {"db_host": host, "db_name": dbname, "isolated": isolated, "approval_id": approval or None}
    if host != expect_host or url.scheme != "postgresql":
        return {**base, "ok": False, "status": "HOLD_TARGET_MISMATCH"}, 2
    if not cs.schema_ready(db.engine):
        return {**base, "ok": False, "status": "HOLD_SCHEMA_NOT_APPLIED"}, 2
    return base, None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("coupang")
    c.add_argument("--package", required=True)
    c.add_argument("--expect-package-sha", required=True)
    c.add_argument("--reconcile-package")
    c.add_argument("--expect-reconcile-sha")
    sm = sub.add_parser("smartstore")
    sm.add_argument("--pause-sec", type=float, default=0.5)
    for p in (c, sm):
        p.add_argument("--expect-host", required=True)
        p.add_argument("--date-from")
        p.add_argument("--date-to")
        p.add_argument("--apply", action="store_true")
        p.add_argument("--report")
    a = ap.parse_args(argv)
    if a.cmd == "smartstore" and not (a.date_from and a.date_to):
        ap.error("--date-from and --date-to are required")
    if a.cmd == "coupang" and bool(a.reconcile_package) != bool(a.expect_reconcile_sha):
        ap.error("--reconcile-package and --expect-reconcile-sha go together")
    import db

    base, rc = _target_guard(a.expect_host)
    if rc is not None:
        print(json.dumps(base, ensure_ascii=False))
        return rc
    if a.apply and not base["isolated"] and not base["approval_id"]:
        print(json.dumps({**base, "ok": False, "status": "HOLD_OPERATIONAL_BACKFILL_NOT_APPROVED"}, ensure_ascii=False))
        return 3
    lo = date.fromisoformat(a.date_from) if a.date_from else None
    hi = date.fromisoformat(a.date_to) if a.date_to else None
    if a.cmd == "coupang":
        from online_sales_import import parse_coupang_wing_metrics_xlsx

        out = run_coupang_backfill(db.SessionLocal, legacy_model=db.NaverCommerceProductSalesDaily, package_dir=Path(a.package),
                                   expect_package_sha=a.expect_package_sha, parse=parse_coupang_wing_metrics_xlsx, date_from=lo, date_to=hi, apply=a.apply,
                                   reconcile_dir=Path(a.reconcile_package) if a.reconcile_package else None,
                                   expect_reconcile_sha=a.expect_reconcile_sha)
    else:
        fetch = None
        if a.apply:
            import main as main_module

            fetch = naver_detail_fetcher(main_module)
        out = run_smartstore_backfill(db.SessionLocal, raw_model=db.NaverCommerceProductOrderRaw, legacy_model=db.NaverCommerceProductSalesDaily,
                                      date_from=lo, date_to=hi, fetch=fetch, apply=a.apply, pause_sec=a.pause_sec)
    out = {**base, **out}
    text = json.dumps(out, ensure_ascii=False, default=str)
    if a.report:
        Path(a.report).write_text(text, encoding="utf-8")
    print("BACKFILL_JSON " + text)
    return 0 if out.get("ok") else 5


if __name__ == "__main__":
    sys.exit(main())
