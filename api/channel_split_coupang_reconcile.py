"""Coupang 2026-11-16..22 channel reconciliation against the NAS stored Wing snapshot (Owner decision
RELEASE_2_COUPANG_EVIDENCE_TIER_BACKFILL_APPROVED).

The NAS aggregated these seven days from Wing files that no longer exist, so the 387-day package lists them as
EXACT_SOURCE_MATCH but their fingerprints cannot match. Only the dates in ALLOWED may be reconciled, each with its
fixed tier; any other date keeps the regular exact/re-download gates. The legacy daily table is read, never written.

Tiers:
  REEXPORT_METRICS_MATCH          existing re-download gate (option set and five metrics equal) via sales_channel_split
  NAS_METRICS_ZERO_ROW_DIFF       re-download file and NAS rows hold the same options with non-zero metrics and equal
                                  five metrics; they differ only in all-zero option rows. Rows carry the NAS values.
  NAS_SNAPSHOT_OPTION_CLASSIFIED  NAS stored option values unchanged, each option's sales method taken from the
                                  package's re-download files (an option must show exactly one confirmed method)

  python channel_split_coupang_reconcile.py build --spec <json> --out <dir>
  python channel_split_coupang_reconcile.py verify --tar <tar> --expect-tar-sha <sha256> --dest <empty dir> --expect-package-sha <sha256>
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import sys
import tarfile
from datetime import date
from pathlib import Path
from typing import Any, Callable

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

import sales_channel_split as cs

PACKAGE_NAME = "coupang_reconcile_7d"
MANIFEST = "reconcile_manifest.json"
MANIFEST_SHA = "reconcile_manifest.sha256"
FILES_DIR = "files"
TAR_MTIME = 1767225600

TIER_REEXPORT = cs.EVIDENCE_REEXPORT_METRICS
TIER_ZERO_ROW = cs.EVIDENCE_NAS_ZERO_ROW_DIFF
TIER_SNAPSHOT = cs.EVIDENCE_NAS_SNAPSHOT_OPTION
TIERS = (TIER_REEXPORT, TIER_ZERO_ROW, TIER_SNAPSHOT)
ALLOWED = {
    "2026-11-16": TIER_REEXPORT, "2026-11-18": TIER_REEXPORT, "2026-11-19": TIER_REEXPORT,
    "2026-11-17": TIER_ZERO_ROW, "2026-11-20": TIER_ZERO_ROW, "2026-11-21": TIER_ZERO_ROW,
    "2026-11-22": TIER_SNAPSHOT,
}
_F = cs._COMPARE_FIELDS


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


# ------------------------------------------------------------------------------------------------- package
def build(spec_path: Path, out: Path) -> dict:
    """spec: {"dates": [{"date", "tier", "file"?, "nas_stored_sha256"}], "method_files": [path, ...]} (paths read only)."""
    spec = json.loads(Path(spec_path).read_text(encoding="utf-8-sig"))
    blobs: dict[str, bytes] = {}

    def add(path: str) -> str:
        raw = Path(path).read_bytes()
        sha = _sha(raw)
        blobs[sha] = raw
        return sha

    dates = []
    for d in sorted(spec["dates"], key=lambda x: x["date"]):
        e = {"date": d["date"], "tier": d["tier"], "nas_stored_sha256": d["nas_stored_sha256"]}
        if d.get("file"):
            e["file_sha256"] = add(d["file"])
        dates.append(e)
    method = sorted({add(p) for p in spec["method_files"]} | {e["file_sha256"] for e in dates if e.get("file_sha256")})
    problems = check_dates(dates)
    if problems:
        return {"ok": False, "status": "HOLD_RECONCILE_SPEC", "problems": problems}
    root = out / PACKAGE_NAME
    if root.exists() or (out / f"{PACKAGE_NAME}.tar").exists():
        return {"ok": False, "status": "HOLD_OUTPUT_EXISTS"}
    manifest = {
        "package": PACKAGE_NAME,
        "policy": "Owner RELEASE_2_COUPANG_EVIDENCE_TIER_BACKFILL_APPROVED. 지정 7일만. NAS 기존 수치 불변, 원본 파일 재현 불가 날짜를 원본 일치로 표시하지 않음",
        "dates": dates,
        "method_files": method,
    }
    mbytes = json.dumps(manifest, ensure_ascii=False, indent=1, sort_keys=True).encode("utf-8")
    msha = _sha(mbytes)
    members = [(MANIFEST, mbytes), (MANIFEST_SHA, (msha + "\n").encode())] + [(f"{FILES_DIR}/{s}.xlsx", blobs[s]) for s in sorted(blobs)]
    (root / FILES_DIR).mkdir(parents=True)
    for name, data in members:
        (root / name).write_bytes(data)
    tar_path = out / f"{PACKAGE_NAME}.tar"
    with tarfile.open(tar_path, "w", format=tarfile.PAX_FORMAT) as t:
        for d in (PACKAGE_NAME, f"{PACKAGE_NAME}/{FILES_DIR}"):
            ti = tarfile.TarInfo(d)
            ti.type, ti.mode, ti.mtime, ti.uid, ti.gid, ti.uname, ti.gname = tarfile.DIRTYPE, 0o555, TAR_MTIME, 0, 0, "", ""
            t.addfile(ti)
        for name, data in sorted(members):
            ti = tarfile.TarInfo(f"{PACKAGE_NAME}/{name}")
            ti.size, ti.mode, ti.mtime, ti.uid, ti.gid, ti.uname, ti.gname = len(data), 0o444, TAR_MTIME, 0, 0, "", ""
            t.addfile(ti, io.BytesIO(data))
    tsha = _sha(tar_path.read_bytes())
    (out / f"{PACKAGE_NAME}.tar.sha256").write_text(f"{tsha}  {PACKAGE_NAME}.tar\n", encoding="ascii")
    return {"ok": True, "status": "RECONCILE_PACKAGE_BUILT", "package_sha256": msha, "tar_sha256": tsha, "dates": len(dates), "files": len(blobs)}


def check_dates(dates: list[dict]) -> list[dict]:
    """Every date must be in ALLOWED with its fixed tier; file tiers need a file, the snapshot tier must not have one."""
    out = []
    seen = set()
    for e in dates:
        d, tier = e.get("date"), e.get("tier")
        if d in seen:
            out.append({"date": d, "reason": "duplicate_date"})
        seen.add(d)
        if ALLOWED.get(d) != tier:
            out.append({"date": d, "reason": "date_or_tier_not_allowed"})
        elif (tier == TIER_SNAPSHOT) == bool(e.get("file_sha256")):
            out.append({"date": d, "reason": "file_rule"})
        if not e.get("nas_stored_sha256"):
            out.append({"date": d, "reason": "nas_stored_sha256_missing"})
    return out


def verify_extracted(root: Path, *, expect_package_sha: str) -> dict:
    root = Path(root)
    mpath = root / MANIFEST
    if not mpath.is_file():
        return {"ok": False, "status": "HOLD_RECONCILE_MANIFEST_MISSING"}
    mbytes = mpath.read_bytes()
    msha = _sha(mbytes)
    recorded = (root / MANIFEST_SHA).read_text(encoding="ascii").strip() if (root / MANIFEST_SHA).is_file() else ""
    if msha != recorded or msha != expect_package_sha:
        return {"ok": False, "status": "HOLD_RECONCILE_MANIFEST_SHA256_MISMATCH", "package_sha256": msha}
    manifest = json.loads(mbytes)
    listed = set(manifest["method_files"])
    present = {p.name[:-5] for p in (root / FILES_DIR).iterdir() if p.is_file() and p.name.endswith(".xlsx")}
    extra = sum(1 for p in (root / FILES_DIR).iterdir() if p.is_file()) - len(present)
    checks = {
        "dates": len(manifest["dates"]),
        "date_problems": check_dates(manifest["dates"]),
        "missing_files": len(listed - present),
        "extra_files": len(present - listed) + extra,
        "file_sha256_mismatch": sum(1 for s in listed & present if _sha((root / FILES_DIR / f"{s}.xlsx").read_bytes()) != s),
        "date_file_not_listed": sum(1 for e in manifest["dates"] if e.get("file_sha256") and e["file_sha256"] not in listed),
    }
    ok = not checks["date_problems"] and not any(checks[k] for k in ("missing_files", "extra_files", "file_sha256_mismatch", "date_file_not_listed"))
    return {"ok": ok, "status": "RECONCILE_PACKAGE_VERIFIED" if ok else "HOLD_RECONCILE_PACKAGE_INVALID", "package_sha256": msha,
            "checks": checks, "manifest": manifest}


def verify_tar(tar_path: Path, *, expect_tar_sha: str, dest: Path, expect_package_sha: str) -> dict:
    tsha = _sha(Path(tar_path).read_bytes())
    if tsha != expect_tar_sha:
        return {"ok": False, "status": "HOLD_TAR_SHA256_MISMATCH", "tar_sha256": tsha}
    if dest.exists() and any(dest.iterdir()):
        return {"ok": False, "status": "HOLD_DEST_NOT_EMPTY"}
    with tarfile.open(tar_path) as t:
        members = t.getmembers()
        unsafe = [m.name for m in members if m.name.startswith(("/", "\\")) or ".." in Path(m.name).parts
                  or not (m.isfile() or m.isdir()) or not (m.name == PACKAGE_NAME or m.name.startswith(PACKAGE_NAME + "/"))]
        if unsafe:
            return {"ok": False, "status": "HOLD_TAR_UNSAFE_MEMBERS", "count": len(unsafe)}
        dest.mkdir(parents=True, exist_ok=True)
        for m in members:
            target = dest / m.name
            if m.isdir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(t.extractfile(m).read())
    root = dest / PACKAGE_NAME
    if os.name == "posix":
        for p in sorted(root.rglob("*"), key=lambda x: len(x.parts), reverse=True):
            os.chmod(p, 0o550 if p.is_dir() else 0o440)
        os.chmod(root, 0o550)
    out = verify_extracted(root, expect_package_sha=expect_package_sha)
    out.pop("manifest", None)
    return {**out, "tar_sha256": tsha, "extracted_to": str(root)}


# ------------------------------------------------------------------------------------------- method map
def option_methods(root: Path, manifest: dict, parse: Callable[..., dict]) -> dict:
    """option id -> (channel_code, raw value) over every package file; an option with two confirmed methods is a conflict
    and unconfirmed/other values never count as a method."""
    seen: dict[int, dict[str, str]] = {}
    failed = 0
    for s in manifest["method_files"]:
        parsed = parse((Path(root) / FILES_DIR / f"{s}.xlsx").read_bytes(), target_date=None)
        if not parsed.get("ok"):
            failed += 1
            continue
        for r in parsed.get("rows") or []:
            code, raw, status = cs.coupang_channel(r.get("sales_method_raw"))
            if status != cs.CONFIRMED:
                continue
            seen.setdefault(int(r["product_id"]), {}).setdefault(code, raw)
    conflicts = sorted(k for k, v in seen.items() if len(v) > 1)
    return {"methods": {k: next(iter(v.items())) for k, v in seen.items() if len(v) == 1}, "conflicts": conflicts, "parse_failed": failed}


# ------------------------------------------------------------------------------------------------ writers
def _nonzero(metrics: dict[int, tuple]) -> dict[int, tuple]:
    return {k: v for k, v in metrics.items() if any(v)}


def _exact_codes(s: Session, opts: list[int]) -> dict[int, set]:
    t = cs.channel_daily_table
    out: dict[int, set] = {}
    for pid, code in s.execute(select(t.c.product_id, t.c.channel_code).where(and_(
            t.c.source == cs.COUPANG_SOURCE, t.c.source_evidence == cs.EVIDENCE_EXACT_SOURCE, t.c.product_id.in_(sorted(set(opts))))).distinct()).all():
        out.setdefault(int(pid), set()).add(code)
    return out


def _nas_rows_with_methods(s: Session, legacy: list, methods: dict, file_methods: dict[int, tuple] | None,
                           evidence: str, metrics_sha: str, reference: str) -> tuple[list[dict] | None, dict | None]:
    recs = []
    for r in legacy:
        pid = int(r.product_id)
        m = (file_methods or {}).get(pid) or methods.get(pid)
        if not m:
            return None, {"ok": False, "reason": "option_sales_method_unknown"}
        if pid in methods and methods[pid][0] != m[0]:
            return None, {"ok": False, "reason": "option_sales_method_conflict"}
        recs.append({"product_id": pid, "sales_method_raw": m[1], "product_name": r.product_name, "option_name": r.option_name,
                     "refund_order_count": r.refund_order_count, **{f: getattr(r, f) for f in _F}})
    rows = cs.coupang_channel_daily_records(legacy[0].date, recs, metrics_sha, evidence=evidence, reference_sha256=reference)
    if any(x["classification_status"] != cs.CONFIRMED for x in rows):
        return None, {"ok": False, "reason": "option_sales_method_unknown"}
    exact = _exact_codes(s, [x["product_id"] for x in rows])
    if any(exact.get(x["product_id"]) and x["channel_code"] not in exact[x["product_id"]] for x in rows):
        return None, {"ok": False, "reason": "sales_method_conflict_with_exact_source"}
    if cs._option_metrics(rows) != cs._option_metrics(legacy):
        return None, {"ok": False, "reason": "nas_metrics_not_preserved"}
    return rows, None


def _legacy_for(s: Session, legacy_model: Any, d: date, nas_sha: str) -> tuple[list, dict | None]:
    m = legacy_model
    legacy = s.query(m).filter(m.date == d, m.source == cs.COUPANG_SOURCE).all()
    if not legacy:
        return legacy, {"ok": False, "reason": "legacy_missing"}
    if {str(r.source_file_sha256 or "") for r in legacy} != {nas_sha}:
        return legacy, {"ok": False, "reason": "nas_snapshot_changed"}
    if s.execute(select(func.count()).where(and_(cs.channel_daily_table.c.date == d, cs.channel_daily_table.c.source == cs.COUPANG_SOURCE,
                                                  cs.channel_daily_table.c.source_evidence == cs.EVIDENCE_EXACT_SOURCE))).scalar():
        return legacy, {"ok": False, "reason": "exact_source_rows_exist"}
    return legacy, None


def _write(s: Session, d: date, rows: list[dict], evidence: str) -> dict:
    try:
        cs._replace_channel_rows(s, d, cs.COUPANG_SOURCE, rows)
        s.commit()
    except Exception:
        s.rollback()
        raise
    return {"ok": True, "channel_rows": len(rows), "evidence": evidence}


def reconcile_zero_row(session_factory: Callable[[], Session], *, target_date: date, records: list[dict], file_sha256: str,
                       nas_sha: str, methods: dict, legacy_model: Any) -> dict:
    opts = [int(r.get("product_id") or 0) for r in records or []]
    if not opts or any(o <= 0 for o in opts):
        return {"ok": False, "reason": "invalid_option_id"}
    if len(opts) != len(set(opts)):
        return {"ok": False, "reason": "duplicate_option_rows"}
    if file_sha256 == nas_sha:
        return {"ok": False, "reason": "fingerprint_matches_use_exact_path"}
    m = legacy_model
    with session_factory() as s:
        legacy, hold = _legacy_for(s, m, target_date, nas_sha)
        if hold:
            return hold
        mine, theirs = _nonzero(cs._option_metrics(records)), _nonzero(cs._option_metrics(legacy))
        if not mine or set(mine) != set(theirs):
            return {"ok": False, "reason": "nonzero_option_set_mismatch"}
        if any(mine[k] != theirs[k] for k in mine):
            return {"ok": False, "reason": "option_metrics_mismatch"}
        zero_diff = len(set(cs._option_metrics(records)) ^ set(cs._option_metrics(legacy)))
        if not zero_diff:
            return {"ok": False, "reason": "no_zero_row_difference_use_reexport_path"}
        totals = [round(sum(v[i] for v in mine.values()), 2) for i in range(len(_F))]
        sums = [func.sum(getattr(m, f)) for f in _F]
        for (other, *vals) in s.execute(select(m.date, *sums).where(and_(m.source == cs.COUPANG_SOURCE, m.date != target_date))
                                        .group_by(m.date)).all():
            if [round(float(v or 0), 2) for v in vals] != totals:
                continue
            if _nonzero(cs._option_metrics(s.query(m).filter(m.date == other, m.source == cs.COUPANG_SOURCE).all())) == mine:
                return {"ok": False, "reason": "date_not_unique"}
        file_methods = {}
        for r in records:
            code, raw, status = cs.coupang_channel(r.get("sales_method_raw"))
            if status == cs.CONFIRMED:
                file_methods[int(r["product_id"])] = (code, raw)
        if any(int(r["product_id"]) not in file_methods for r in records if int(r["product_id"]) in mine):
            return {"ok": False, "reason": "sales_method_not_confirmed"}
        rows, hold = _nas_rows_with_methods(s, legacy, methods, file_methods, TIER_ZERO_ROW, nas_sha, file_sha256)
        if hold:
            return hold
        out = _write(s, target_date, rows, TIER_ZERO_ROW)
    return {**out, "zero_rows_differing": zero_diff}


def reconcile_snapshot(session_factory: Callable[[], Session], *, target_date: date, nas_sha: str, methods: dict, methods_sha: str,
                       legacy_model: Any) -> dict:
    with session_factory() as s:
        legacy, hold = _legacy_for(s, legacy_model, target_date, nas_sha)
        if hold:
            return hold
        rows, hold = _nas_rows_with_methods(s, legacy, methods, None, TIER_SNAPSHOT, nas_sha, "option_methods:" + methods_sha)
        if hold:
            return hold
        return _write(s, target_date, rows, TIER_SNAPSHOT)


def run_reconcile_date(session_factory: Callable[[], Session], *, entry: dict, root: Path, methods: dict, methods_sha: str,
                       parse: Callable[..., dict], legacy_model: Any) -> dict:
    d = date.fromisoformat(entry["date"])
    tier = entry["tier"]
    if ALLOWED.get(entry["date"]) != tier:
        return {"ok": False, "reason": "date_or_tier_not_allowed"}
    if tier == TIER_SNAPSHOT:
        return reconcile_snapshot(session_factory, target_date=d, nas_sha=entry["nas_stored_sha256"], methods=methods, methods_sha=methods_sha,
                                  legacy_model=legacy_model)
    raw = (Path(root) / FILES_DIR / f"{entry['file_sha256']}.xlsx").read_bytes()
    if _sha(raw) != entry["file_sha256"]:
        return {"ok": False, "reason": "package_file_changed"}
    parsed = parse(raw, target_date=d)
    if not parsed.get("ok"):
        return {"ok": False, "reason": "parse_failed"}
    if tier == TIER_REEXPORT:
        with session_factory() as s:
            _legacy, hold = _legacy_for(s, legacy_model, d, entry["nas_stored_sha256"])
        if hold:
            return hold
        return cs.backfill_coupang_reexport_rows(session_factory, target_date=d, records=parsed["rows"], file_sha256=entry["file_sha256"],
                                                 legacy_model=legacy_model)
    return reconcile_zero_row(session_factory, target_date=d, records=parsed["rows"], file_sha256=entry["file_sha256"],
                              nas_sha=entry["nas_stored_sha256"], methods=methods, legacy_model=legacy_model)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--spec", required=True)
    b.add_argument("--out", required=True)
    v = sub.add_parser("verify")
    v.add_argument("--tar", required=True)
    v.add_argument("--expect-tar-sha", required=True)
    v.add_argument("--dest", required=True)
    v.add_argument("--expect-package-sha", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "build":
        out = build(Path(a.spec), Path(a.out))
    else:
        out = verify_tar(Path(a.tar), expect_tar_sha=a.expect_tar_sha, dest=Path(a.dest), expect_package_sha=a.expect_package_sha)
    print("RECONCILE_JSON " + json.dumps(out, ensure_ascii=False))
    return 0 if out.get("ok") else 5


if __name__ == "__main__":
    sys.exit(main())
