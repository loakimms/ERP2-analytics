"""One-day Coupang channel split from a re-downloaded Wing file (REEXPORT_METRICS_MATCH gate).

Runs inside the analytics API container (cwd /app). Uses sales_channel_split.backfill_coupang_reexport_rows, the same gate
the 387-day backfill uses for re-downloaded files: option set and five metrics must equal the stored legacy rows, the
date must be unique, every sales method must be confirmed and agree with exact-source rows. The legacy table is never
written. Default is a check only; --apply writes the channel rows when every check passes.

  python channel_split_reexport_one_day.py --file /tmp/wing.xlsx --date 2026-11-23 [--apply]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, "/app")

import db  # noqa: E402
import sales_channel_split as cs  # noqa: E402
from online_sales_import import parse_coupang_wing_metrics_xlsx  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", required=True)
    ap.add_argument("--date", required=True)
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args()
    d = date.fromisoformat(a.date)
    raw = Path(a.file).read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    parsed = parse_coupang_wing_metrics_xlsx(raw, target_date=d)
    out: dict = {"date": d.isoformat(), "file_sha256": sha, "parse_ok": bool(parsed.get("ok")), "parsed_rows": len(parsed.get("rows") or [])}
    if not parsed.get("ok"):
        out.update(ok=False, status="HOLD_PARSE_FAILED")
        print("REEXPORT_JSON " + json.dumps(out, ensure_ascii=False))
        return 5
    m = db.NaverCommerceProductSalesDaily
    rows = parsed["rows"]
    with db.SessionLocal() as s:
        legacy = s.query(m).filter(m.date == d, m.source == cs.COUPANG_SOURCE).all()
        mine, theirs = cs._option_metrics(rows), cs._option_metrics(legacy)
        out.update(
            legacy_rows=len(legacy),
            legacy_sha256=sorted({str(r.source_file_sha256 or "") for r in legacy}),
            file_amount=round(sum(float(r.get("amount") or 0) for r in rows), 2),
            legacy_amount=round(sum(float(r.amount or 0) for r in legacy), 2),
            option_set_equal=set(mine) == set(theirs),
            options_differing=sum(1 for k in mine if k in theirs and mine[k] != theirs[k]),
            sales_methods={},
        )
        for r in rows:
            code = cs.coupang_channel(r.get("sales_method_raw"))[0]
            out["sales_methods"][code] = out["sales_methods"].get(code, 0) + 1
    if not a.apply:
        ok = out["option_set_equal"] and out["options_differing"] == 0
        out.update(ok=ok, status="CHECK_READY" if ok else "CHECK_HOLD")
        print("REEXPORT_JSON " + json.dumps(out, ensure_ascii=False))
        return 0 if ok else 5
    res = cs.backfill_coupang_reexport_rows(db.SessionLocal, target_date=d, records=rows, file_sha256=sha, legacy_model=m)
    out.update(result=res, ok=bool(res.get("ok")), status="APPLIED" if res.get("ok") else "HOLD_" + str(res.get("reason")))
    print("REEXPORT_JSON " + json.dumps(out, ensure_ascii=False, default=str))
    return 0 if res.get("ok") else 5


if __name__ == "__main__":
    sys.exit(main())
