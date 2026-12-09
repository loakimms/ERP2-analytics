"""Gold-sheet check for the list approval workflow (Owner 2026-11-27): the machine product check, the simple-approval
class and the reuse class are compared with the filled 229-row answer sheet. Read-only; it never writes an approval.
The gate passes only when every row is answered and there are 0 errors."""
import csv
import json
import sys

import review_reply_knowledge_claim_approval as ca
import review_reply_knowledge_simple_review as sr

COL_KEY = "지식 키"
ANSWERS = (("책임자_사람판단필요(Y/N)", "CS_사람판단필요(Y/N)"), ("책임자_정답분류(C1~C5)", "CS_정답분류(C1~C5)"))
COL_PRODUCT_OK = "CS_제품대조맞음(Y/N)"


def _answer(row: dict, cols: tuple[str, ...]) -> str:
    for c in cols:
        v = (row.get(c) or "").strip().upper()
        if v:
            return v
    return ""


def check_rows(ctx: ca.Context, records: list[dict], rows: list[dict]) -> dict:
    triages = sr.queue_triage(ctx, records)
    out = {"rows": len(rows), "unanswered": 0, "unknown_units": 0, "errors": {"product_check": 0, "simple_approval": 0, "reuse_class": 0},
           "details": []}
    for row in rows:
        key = (row.get(COL_KEY) or "").strip()
        unit = ctx.registry["units"].get(key)
        if unit is None:
            out["unknown_units"] += 1
            continue
        need_person = _answer(row, ANSWERS[0])
        reuse_answer = _answer(row, ANSWERS[1])
        product_ok = (row.get(COL_PRODUCT_OK) or "").strip().upper()
        if not (need_person and reuse_answer and product_ok):
            out["unanswered"] += 1
            continue
        t = triages.get(key) or {}
        differences = sr.member_differences(unit, ca.admin_claims_index(), sr.risk_module.assess(unit))
        verdict = sr.machine_product_check(unit, differences)["verdict"]
        quick = sr.quick_row(ctx, unit, records, {"status": sr.ST_PENDING if t.get("triage") != sr.DETAILED else sr.ST_HOLD})
        cls, _peer = sr.reuse_class(ctx, unit, records)
        wrong = []
        if product_ok == "N":
            wrong.append("product_check")
        if quick.get("simple_ok") and need_person == "Y":
            wrong.append("simple_approval")
        if reuse_answer in sr.REUSE_CLASSES and reuse_answer != cls:
            wrong.append("reuse_class")
        for w in wrong:
            out["errors"][w] += 1
        if wrong:
            out["details"].append({"row": row.get("번호"), "errors": wrong, "machine_product": verdict, "reuse_class": cls,
                                   "simple_ok": bool(quick.get("simple_ok"))})
    out["gate"] = "PASS" if not out["unanswered"] and not out["unknown_units"] and not sum(out["errors"].values()) else "HOLD"
    return out


def main(path: str) -> int:
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    from db import SessionLocal
    with SessionLocal() as db:
        ctx = ca.Context(db)
        result = check_rows(ctx, ca.load_records(db) or [], rows)
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0 if result["gate"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
