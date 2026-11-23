"""Coupang Wing 387-day source package (standard library only, so it runs on the dev PC, in the API image or on NAS).

build   reads the archived files listed in the source manifest (never modifies them) and writes a package folder and a
        reproducible tar (fixed order, mtime, owner, mode) with its SHA-256.
verify  checks the tar SHA-256, refuses unsafe members, extracts into an empty folder, checks every file and locks the
        permissions (files 0440, folders 0550 on POSIX).
check   re-verifies an extracted package folder (used by the backfill runner before any write).

  python channel_split_wing_package.py build --source-manifest <json> --source-root <dir> --out <dir>
  python channel_split_wing_package.py verify --tar <tar> --expect-tar-sha <sha256> --dest <empty dir> --expect-package-sha <sha256>
  python channel_split_wing_package.py check --package <dir> --expect-package-sha <sha256>
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import stat
import sys
import tarfile
from datetime import date, timedelta
from pathlib import Path

PACKAGE_NAME = "coupang_wing_387"
MANIFEST = "package_manifest.json"
MANIFEST_SHA = "package_manifest.sha256"
FILES_DIR = "files"
EVIDENCE = ("EXACT_SOURCE_MATCH", "REEXPORT_METRICS_MATCH")
EXPECTED = {"date_from": "2025-11-01", "date_to": "2026-11-22", "count": 387,
            "evidence": {"EXACT_SOURCE_MATCH": 129, "REEXPORT_METRICS_MATCH": 258}}
TAR_MTIME = 1767225600  # 2026-01-01T00:00:00Z


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _entry_checks(entries: list[dict]) -> dict:
    dates = [e["date"] for e in entries]
    shas = [e["sha256"] for e in entries]
    lo, hi = date.fromisoformat(EXPECTED["date_from"]), date.fromisoformat(EXPECTED["date_to"])
    full = {(lo + timedelta(days=i)).isoformat() for i in range((hi - lo).days + 1)}
    return {
        "count": len(entries),
        "duplicate_dates": len(dates) - len(set(dates)),
        "duplicate_sha256": len(shas) - len(set(shas)),
        "missing_dates": len(full - set(dates)),
        "unexpected_dates": len(set(dates) - full),
        "evidence": {k: sum(1 for e in entries if e.get("recovery_evidence") == k) for k in EVIDENCE},
        "unknown_evidence": sum(1 for e in entries if e.get("recovery_evidence") not in EVIDENCE),
    }


def _entries_ok(c: dict) -> bool:
    return (c["count"] == EXPECTED["count"] and c["duplicate_dates"] == 0 and c["duplicate_sha256"] == 0 and c["missing_dates"] == 0
            and c["unexpected_dates"] == 0 and c["unknown_evidence"] == 0 and c["evidence"] == EXPECTED["evidence"])


def build(source_manifest: Path, source_root: Path, out: Path) -> dict:
    src = json.loads(source_manifest.read_text(encoding="utf-8-sig"))
    entries, problems = [], []
    for f in sorted(src["files"], key=lambda x: x["date"]):
        raw = (source_root / f["archive_file"]).read_bytes()
        if sha256_bytes(raw) != f["sha256"]:
            problems.append({"date": f["date"], "reason": "source_sha256_mismatch"})
            continue
        entries.append({"date": f["date"], "file": f"{FILES_DIR}/wing_{f['date']}.xlsx", "sha256": f["sha256"], "bytes": len(raw),
                        "recovery_evidence": f["recovery_evidence"], "trace": f.get("trace"), "source_archive_file": f["archive_file"],
                        "_raw": raw})
    checks = _entry_checks(entries)
    if problems or not _entries_ok(checks):
        return {"ok": False, "status": "HOLD_PACKAGE_BUILD", "problems": problems, "checks": checks}
    pkg_dir = out / PACKAGE_NAME
    if pkg_dir.exists() or (out / f"{PACKAGE_NAME}.tar").exists():
        return {"ok": False, "status": "HOLD_OUTPUT_EXISTS"}
    (pkg_dir / FILES_DIR).mkdir(parents=True)
    manifest = {
        "package": PACKAGE_NAME,
        "source": "coupang_wing",
        "date_from": EXPECTED["date_from"],
        "date_to": EXPECTED["date_to"],
        "count": len(entries),
        "evidence_counts": checks["evidence"],
        "source_manifest_sha256": sha256_bytes(source_manifest.read_bytes()),
        "policy": "원본 파일 무수정 사본. EXACT_SOURCE_MATCH=운영 집계 기록 파일과 SHA-256 동일, REEXPORT_METRICS_MATCH=재다운로드 파일(옵션별 수치만 운영 집계와 동일)",
        "entries": [{k: v for k, v in e.items() if k != "_raw"} for e in entries],
    }
    mbytes = json.dumps(manifest, ensure_ascii=False, indent=1, sort_keys=True).encode("utf-8")
    msha = sha256_bytes(mbytes)
    members = [(MANIFEST, mbytes), (MANIFEST_SHA, (msha + "\n").encode())] + [(e["file"], e["_raw"]) for e in entries]
    for name, data in members:
        p = pkg_dir / name
        p.write_bytes(data)
        os.chmod(p, 0o444)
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
    tsha = sha256_bytes(tar_path.read_bytes())
    (out / f"{PACKAGE_NAME}.tar.sha256").write_text(f"{tsha}  {PACKAGE_NAME}.tar\n", encoding="ascii")
    return {"ok": True, "status": "PACKAGE_BUILT", "package_sha256": msha, "tar_sha256": tsha, "tar_bytes": tar_path.stat().st_size, "checks": checks}


def _perm_problems(root: Path) -> int | None:
    if os.name != "posix":
        return None
    bad = 0
    for p in [root, *root.rglob("*")]:
        mode = p.stat().st_mode
        if mode & (stat.S_IWGRP | stat.S_IWOTH | stat.S_IWUSR):
            bad += 1
    return bad


def verify_extracted(package_dir: Path, *, expect_package_sha: str) -> dict:
    package_dir = Path(package_dir)
    mpath = package_dir / MANIFEST
    if not mpath.is_file():
        return {"ok": False, "status": "HOLD_MANIFEST_MISSING"}
    mbytes = mpath.read_bytes()
    msha = sha256_bytes(mbytes)
    recorded = (package_dir / MANIFEST_SHA).read_text(encoding="ascii").strip() if (package_dir / MANIFEST_SHA).is_file() else ""
    if msha != recorded or msha != expect_package_sha:
        return {"ok": False, "status": "HOLD_MANIFEST_SHA256_MISMATCH", "package_sha256": msha}
    manifest = json.loads(mbytes)
    entries = manifest["entries"]
    checks = _entry_checks(entries)
    listed = {e["file"] for e in entries}
    present = {p.relative_to(package_dir).as_posix() for p in (package_dir / FILES_DIR).rglob("*") if p.is_file()}
    checks["missing_files"] = len(listed - present)
    checks["extra_files"] = len(present - listed)
    checks["file_sha256_mismatch"] = sum(1 for e in entries if e["file"] in present and sha256_bytes((package_dir / e["file"]).read_bytes()) != e["sha256"])
    checks["writable_paths"] = _perm_problems(package_dir)
    ok = (_entries_ok(checks) and checks["missing_files"] == 0 and checks["extra_files"] == 0 and checks["file_sha256_mismatch"] == 0
          and checks["writable_paths"] in (0, None))
    return {"ok": ok, "status": "PACKAGE_VERIFIED" if ok else "HOLD_PACKAGE_INVALID", "package_sha256": msha, "checks": checks, "manifest": manifest}


def verify_tar(tar_path: Path, *, expect_tar_sha: str, dest: Path, expect_package_sha: str) -> dict:
    tsha = sha256_bytes(tar_path.read_bytes())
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


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--source-manifest", required=True)
    b.add_argument("--source-root", required=True)
    b.add_argument("--out", required=True)
    v = sub.add_parser("verify")
    v.add_argument("--tar", required=True)
    v.add_argument("--expect-tar-sha", required=True)
    v.add_argument("--dest", required=True)
    v.add_argument("--expect-package-sha", required=True)
    c = sub.add_parser("check")
    c.add_argument("--package", required=True)
    c.add_argument("--expect-package-sha", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "build":
        out = build(Path(a.source_manifest), Path(a.source_root), Path(a.out))
    elif a.cmd == "verify":
        out = verify_tar(Path(a.tar), expect_tar_sha=a.expect_tar_sha, dest=Path(a.dest), expect_package_sha=a.expect_package_sha)
    else:
        out = verify_extracted(Path(a.package), expect_package_sha=a.expect_package_sha)
        out.pop("manifest", None)
    print("PACKAGE_JSON " + json.dumps(out, ensure_ascii=False))
    return 0 if out.get("ok") else 5


if __name__ == "__main__":
    sys.exit(main())
