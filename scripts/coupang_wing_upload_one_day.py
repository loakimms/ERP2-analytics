"""Apply one Coupang Wing file for one day the way POST /sales/import/coupang-wing does (no HTTP, inside the API container).

Uses sales_channel_split.apply_coupang_upload with db.replace_naver_commerce_product_sales_daily_in_session, so the
legacy daily rows, the channel split rows and the upload record of that date are written in one transaction from the
same file. Only the given date is touched. Default prints the parse summary; --apply writes.

  python coupang_wing_upload_one_day.py --file /tmp/wing.xlsx --name "<original file name>" --date 2026-11-23 [--apply]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, "/app")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", required=True)
    ap.add_argument("--name", required=True)
    ap.add_argument("--date", required=True)
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args()
    from online_sales_import import parse_coupang_wing_metrics_xlsx

    import sales_channel_split as cs

    d = date.fromisoformat(a.date)
    raw = Path(a.file).read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    parsed = parse_coupang_wing_metrics_xlsx(raw, target_date=d)
    rows = parsed.get("rows") or []
    out = {"date": d.isoformat(), "file_sha256": sha, "parse_ok": bool(parsed.get("ok")), "parsed_rows": len(rows),
           "order_count": sum(int(r.get("order_count") or 0) for r in rows), "quantity": sum(int(r.get("quantity") or 0) for r in rows),
           "amount": round(sum(float(r.get("amount") or 0) for r in rows), 2),
           "refund_amount": round(sum(float(r.get("refund_amount") or 0) for r in rows), 2)}
    if not parsed.get("ok") or not rows:
        out.update(ok=False, status="HOLD_PARSE_FAILED", errors=parsed.get("errors"))
        print("UPLOAD_JSON " + json.dumps(out, ensure_ascii=False, default=str))
        return 5
    if not a.apply:
        out.update(ok=True, status="CHECK_READY")
        print("UPLOAD_JSON " + json.dumps(out, ensure_ascii=False, default=str))
        return 0
    import db as m

    if not cs.schema_ready(m.engine):
        out.update(ok=False, status="HOLD_SCHEMA_NOT_READY")
        print("UPLOAD_JSON " + json.dumps(out, ensure_ascii=False))
        return 5
    res = cs.apply_coupang_upload(m.SessionLocal, target_date=d, records=rows, file_name=a.name, file_sha256=sha,
                                  legacy_replace_in_session=m.replace_naver_commerce_product_sales_daily_in_session)
    out.update(ok=True, status="APPLIED", legacy_rows=res["legacy_rows"], channel_rows=res["channel_rows"])
    print("UPLOAD_JSON " + json.dumps(out, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
