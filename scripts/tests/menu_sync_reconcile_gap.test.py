"""Gap-only reconcile script check against two in-memory fake APIs (no real DB).

Run: python scripts/tests/menu_sync_reconcile_gap.test.py
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import threading
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "menu-sync-db-reconcile.ps1"

PLAIN = "rank"  # non-group dated table
GROUPED = "snap"  # grouped dated table
UNDATED = "orders"  # undated table


class FakeSide:
    def __init__(self, name: str, protected: bool) -> None:
        self.name = name
        self.protected = protected
        self.rows: dict[str, dict[tuple, dict]] = {PLAIN: {}, GROUPED: {}, UNDATED: {}}
        self.fail_import_on_date: str | None = None
        self.export_rows: list[int] = []
        self.imports = 0

    def summary(self, body: dict) -> dict:
        d0, d1 = body.get("date_from"), body.get("date_to")
        tables = []
        for table, grouped, dated in ((PLAIN, False, True), (GROUPED, True, True), (UNDATED, False, False)):
            if not dated and not body.get("include_undated"):
                continue
            units: dict[tuple, list] = {}
            for key, row in self.rows[table].items():
                if dated and not (d0 <= row["d"] <= d1):
                    continue
                unit = (row["d"] if dated else None, (row["g"],) if grouped else ())
                units.setdefault(unit, []).append(key)
            tables.append(
                {
                    "table_name": table,
                    "available": True,
                    "date_scoped": dated,
                    "grouped": grouped,
                    "decides": True,
                    "units": [
                        {"d": d, "g": list(g), "n": len(keys), "h": hashlib.md5(repr(sorted(keys)).encode()).hexdigest()}
                        for (d, g), keys in sorted(units.items(), key=lambda item: (str(item[0][0]), item[0][1]))
                    ],
                }
            )
        return {
            "ok": True,
            "menus": [
                {"menu_id": "collect", "date_scoped": True, "diffable": True, "import_protected": False, "tables": tables},
                {"menu_id": "review_qna", "date_scoped": False, "diffable": False, "import_protected": self.protected, "tables": []},
            ],
        }

    def export(self, body: dict) -> bytes:
        out: dict[str, list] = {PLAIN: [], GROUPED: [], UNDATED: []}
        for sel in body.get("selections") or []:
            table = sel["table_name"]
            rows = sorted(self.rows[table].items())
            if sel.get("dates"):
                rows = [item for item in rows if item[1]["d"] in sel["dates"]]
            if sel.get("groups"):
                wanted = {tuple(g) for g in sel["groups"]}
                rows = [item for item in rows if (item[1]["g"],) in wanted]
            if "offset" in sel:
                rows = rows[sel["offset"] : sel["offset"] + sel["limit"]]
            out[table].extend([list(key), row] for key, row in rows)
        self.export_rows.append(sum(len(v) for v in out.values()))
        return json.dumps(out).encode()

    def import_bundle(self, data: dict) -> dict:
        self.imports += 1
        inserted = 0
        for table, items in data.items():
            if self.fail_import_on_date and any(row.get("d") == self.fail_import_on_date for _, row in items):
                raise RuntimeError("forced_failure")
            existing_groups = {(row["d"], row["g"]) for row in self.rows[table].values()} if table == GROUPED else set()
            for key, row in items:
                key = tuple(key)
                if table == GROUPED and (row["d"], row["g"]) in existing_groups:
                    continue
                if key not in self.rows[table]:
                    self.rows[table][key] = row
                    inserted += 1
        return {
            "ok": True,
            "imported_tables": [{"table_name": t, "file_name": f"menus/collect/{t}.json", "inserted_row_count": 0} for t in data],
            "counts": {"inserted": inserted, "updated": 0, "deleted": 0},
        }


def make_handler(side: FakeSide):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args) -> None:  # noqa: D401
            return

        def _send(self, code: int, payload: bytes, kind: str = "application/json") -> None:
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_POST(self) -> None:
            raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            if self.path == "/menu-sync/summary":
                self._send(200, json.dumps(side.summary(json.loads(raw))).encode())
            elif self.path == "/menu-sync/export":
                body = json.loads(raw)
                if "selections" not in body:
                    self._send(200, json.dumps({PLAIN: [], GROUPED: [], UNDATED: []}).encode(), "application/zip")
                    return
                self._send(200, side.export(body), "application/zip")
            elif self.path == "/menu-sync/import":
                start = raw.index(b"\r\n\r\n") + 4
                end = raw.rindex(b"\r\n--")
                try:
                    self._send(200, json.dumps(side.import_bundle(json.loads(raw[start:end]))).encode())
                except RuntimeError as exc:
                    self._send(500, json.dumps({"detail": str(exc)}).encode())
            else:
                self._send(404, b"{}")

    return Handler


def start(side: FakeSide) -> tuple[ThreadingHTTPServer, str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(side))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def run(local_url: str, nas_url: str, out_dir: Path, d0: str, d1: str, cap: int = 1000) -> tuple[int, dict, dict]:
    progress = out_dir / "progress.json"
    proc = subprocess.run(
        [
            "pwsh", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(SCRIPT),
            "-LocalApiBaseUrl", local_url, "-NasApiBaseUrl", nas_url,
            "-MenuIdsJson", '["collect","review_qna"]', "-OutDir", str(out_dir),
            "-DateFrom", d0, "-DateTo", d1, "-MaxRowsPerBundle", str(cap), "-ProgressPath", str(progress),
        ],
        input='{"localBearerToken":"t1","nasBearerToken":"t2"}\n',
        capture_output=True, text=True, encoding="utf-8",
    )
    lines = [line for line in proc.stdout.splitlines() if line.startswith("{")]
    if not lines:
        raise AssertionError(f"no json output: {proc.stdout[-2000:]} {proc.stderr[-2000:]}")
    return proc.returncode, json.loads(lines[-1]), json.loads(progress.read_text(encoding="utf-8"))


def days(start: date, count: int) -> list[str]:
    return [(start + timedelta(days=i)).isoformat() for i in range(count)]


def check(condition: bool, label: str) -> None:
    print(("PASS " if condition else "FAIL ") + label)
    if not condition:
        raise SystemExit(1)


def main() -> None:
    local, nas = FakeSide("local", False), FakeSide("nas", True)
    all_days = days(date(2026, 1, 1), 75)
    for i, day in enumerate(all_days):
        for k in range(20):
            row = {"d": day, "g": None}
            local.rows[PLAIN][(day, k)] = row
            if i % 10 != 3:  # NAS is missing every 10th day
                nas.rows[PLAIN][(day, k)] = row
        for g in ("a", "b"):
            grow = {"d": day, "g": g}
            target = nas if (i % 7 == 0 and g == "b") else local  # some groups exist only on NAS
            for k in range(5):
                target.rows[GROUPED][(day, g, k)] = grow
            if target is local and i % 9 != 0:
                for k in range(5):
                    nas.rows[GROUPED][(day, g, k)] = grow
    big_day = all_days[40]
    for k in range(20, 2520):  # one date above the cap on local only
        local.rows[PLAIN][(big_day, k)] = {"d": big_day, "g": None}
    for k in range(30):
        nas.rows[UNDATED][("o", k)] = {"d": None, "g": None}
    local.rows[UNDATED][("o", 0)] = {"d": None, "g": None}

    servers = [start(local), start(nas)]
    (_, local_url), (_, nas_url) = servers
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp)
        # Failure on the second window stops before the third one.
        local.fail_import_on_date = None
        nas.fail_import_on_date = all_days[33]
        code, result, progress = run(local_url, nas_url, out, all_days[0], all_days[-1])
        statuses = [w["status"] for w in result["windows"]]
        check(code == 1 and result["status"] == "failed", "failure exits 1 with failed status")
        check(len(statuses) == 3 and statuses[0] in ("done", "done_with_remaining") and statuses[1] == "failed" and statuses[2] == "pending", f"windows stop at failed window {statuses}")
        check(progress["status"] == "failed" and progress["current_window"] == 2, "progress file records the failed window")
        check(bool(result.get("local_to_nas_bundlePath")) and Path(result["local_to_nas_bundlePath"]).exists(), "failed bundle kept for inspection")

        nas.fail_import_on_date = None
        code, result, progress = run(local_url, nas_url, out, all_days[0], all_days[-1])
        check(code == 0 and result["status"] == "completed", "resume run completes")
        check(all(w["remaining_units"] == 0 for w in result["windows"]), "no remaining units after resume")
        check(max(nas.export_rows + local.export_rows) <= 1000, f"every bundle within cap (max {max(nas.export_rows + local.export_rows)})")
        check(set(local.rows[PLAIN]) == set(nas.rows[PLAIN]), "plain table equal both sides (paging over a 2,520-row date)")
        check({(r['d'], r['g']) for r in local.rows[GROUPED].values()} == {(r['d'], r['g']) for r in nas.rows[GROUPED].values()}, "grouped table has the same groups both sides")
        check(set(local.rows[UNDATED]) == set(nas.rows[UNDATED]), "undated table equal both sides")
        check(not list(out.glob("*.zip")) or len(list(out.glob("*.zip"))) == 1, "successful bundles removed (only the earlier failed one may remain)")

        before = len(nas.export_rows) + len(local.export_rows)
        code, result, _ = run(local_url, nas_url, out, all_days[0], all_days[-1])
        after = len(nas.export_rows) + len(local.export_rows)
        check(code == 0 and after == before, "identical data: compare only, nothing sent")
        check(all(w["status"] == "no_diff" for w in result["windows"]) and result["totals"]["sent_rows"] == 0, "all windows report no_diff")
        check(result["totals"]["skipped_rows"] == result["totals"]["compared_rows"] > 0, "skipped equals compared on identical data")
        check(any("review_qna:local_to_nas_skipped_nas_protected" == n for n in result["undated"]["notes"]), "protected NAS review menu is not sent to NAS")

        # A conflicting group (both sides, different content) is not resent on every run.
        local.rows[GROUPED][(all_days[1], "a", 99)] = {"d": all_days[1], "g": "a"}
        code, result, _ = run(local_url, nas_url, out, all_days[0], all_days[29])
        check(code == 0 and result["totals"]["sent_rows"] == 0 and result["totals"]["policy_conflicts"] == 1, "policy conflict counted, not resent")

        # A group above the cap stops safely.
        huge_day = all_days[60]
        for k in range(1200):
            local.rows[GROUPED][(huge_day, "z", k)] = {"d": huge_day, "g": "z"}
        code, result, _ = run(local_url, nas_url, out, all_days[60], all_days[61])
        check(code == 1 and "HOLD_MENU_SYNC_GROUP_TOO_LARGE" in result["error"], "oversized group stops with HOLD")
    for server, _ in servers:
        server.shutdown()
    print("ALL PASS")


if __name__ == "__main__":
    sys.exit(main())
