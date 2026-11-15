import argparse
import hashlib
import json
import shutil
import subprocess
from datetime import datetime
from pathlib import Path


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def git_lines(root: Path, *args: str) -> list[str]:
    out = subprocess.check_output(["git", "-C", str(root), *args], text=True, encoding="utf-8")
    return [line.strip() for line in out.splitlines() if line.strip()]


def copy_overlay_file(root: Path, candidate: Path, rel: str) -> None:
    src = root / rel
    dst = candidate / "source" / rel
    if not src.exists():
        if dst.exists():
            dst.unlink()
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)


def collect_source_files(source_root: Path) -> dict[str, dict]:
    files: dict[str, dict] = {}
    for path in sorted(p for p in source_root.rglob("*") if p.is_file()):
        rel = "source/" + path.relative_to(source_root).as_posix()
        files[rel] = {"relativePath": rel, "sha256": sha256_file(path), "bytes": path.stat().st_size}
    return files


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo-root", default=str(Path(__file__).resolve().parents[1]))
    parser.add_argument("--candidate-tag", default="")
    parser.add_argument("--reason", default="Local E2E online sales collection candidate")
    args = parser.parse_args()

    root = Path(args.repo_root).resolve()
    baseline = read_json(root / "governance" / "CURRENT_PRODUCTION_BASELINE.json")
    base_tag = str(baseline["runtimeTag"])
    base_manifest_sha = str(baseline["sourceManifestSha256"]).lower()
    source_snapshot = str(baseline.get("sourceSnapshot") or "").strip()
    base_candidate = (root / source_snapshot).resolve() if source_snapshot else root / "releases" / "_candidates" / base_tag
    if not base_candidate.exists():
        raise SystemExit(f"baseline candidate missing: {base_candidate}")

    tag = args.candidate_tag or "analytics_" + datetime.now().strftime("%Y%m%d_%H%M%S")
    candidate = root / "releases" / "_candidates" / tag
    if candidate.exists():
        raise SystemExit(f"candidate already exists: {candidate}")

    shutil.copytree(base_candidate / "source", candidate / "source")
    (candidate / "manifests").mkdir(parents=True, exist_ok=True)

    changed = set(git_lines(root, "diff", "--name-only", "--", "api", "web"))
    changed.update(git_lines(root, "ls-files", "--others", "--exclude-standard", "--", "api", "web"))
    for rel in sorted(changed):
        if rel.startswith(("api/", "web/")):
            copy_overlay_file(root, candidate, rel)

    source_manifest = read_json(base_candidate / "manifests" / "source-manifest.json")
    base_files = {str(item["relativePath"]): str(item["sha256"]).lower() for item in source_manifest.get("files", [])}
    candidate_files = collect_source_files(candidate / "source")

    approved_files: list[dict] = []
    for rel, item in candidate_files.items():
        sha = item["sha256"]
        base_sha = base_files.get(rel)
        if base_sha == sha:
            continue
        entry = {
            "relativePath": rel,
            "classification": "APPROVED_MODIFIED" if base_sha else "APPROVED_NEW",
            "sha256": sha,
            "reason": args.reason,
        }
        if base_sha:
            entry["baseSha256"] = base_sha
        approved_files.append(entry)
    for rel, base_sha in sorted(base_files.items()):
        if rel not in candidate_files:
            approved_files.append(
                {
                    "relativePath": rel,
                    "classification": "APPROVED_DELETED",
                    "reason": args.reason,
                    "baseSha256": base_sha,
                }
            )

    source_commit = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True, encoding="utf-8").strip()
    candidate_manifest = {
        "candidateTag": tag,
        "sourceCommit": source_commit,
        "files": list(candidate_files.values()),
    }
    source_manifest_path = candidate / "manifests" / "source-manifest.json"
    write_json(source_manifest_path, candidate_manifest)

    summary = {
        "BASELINE_UNCHANGED": max(0, len(base_files) - sum(1 for item in approved_files if item["classification"] != "APPROVED_NEW")),
        "APPROVED_NEW": sum(1 for item in approved_files if item["classification"] == "APPROVED_NEW"),
        "APPROVED_MODIFIED": sum(1 for item in approved_files if item["classification"] == "APPROVED_MODIFIED"),
        "APPROVED_DELETED": sum(1 for item in approved_files if item["classification"] == "APPROVED_DELETED"),
        "UNEXPECTED": 0,
    }
    approved_manifest = {
        "baseRuntimeTag": base_tag,
        "baseSourceManifestSha256": base_manifest_sha,
        "sourceCommit": source_commit,
        "createdAt": datetime.now().isoformat(timespec="seconds"),
        "summary": summary,
        "files": approved_files,
    }
    approved_path = candidate / "manifests" / "approved-change-manifest.json"
    write_json(approved_path, approved_manifest)
    approved_sha = sha256_file(approved_path)

    identity = {
        "lineage": "local",
        "sourceCommit": source_commit,
        "baseRuntimeTag": base_tag,
        "baseSourceManifestSha256": base_manifest_sha,
        "candidateTag": tag,
        "createdAt": datetime.now().isoformat(timespec="seconds"),
        "reason": args.reason,
        "approvedChangeManifest": "manifests/approved-change-manifest.json",
        "approvedChangeManifestSha256": approved_sha,
        "candidateSourceManifest": "manifests/source-manifest.json",
    }
    write_json(candidate / "manifests" / "candidate-identity.json", identity)

    print(json.dumps({"candidateTag": tag, "candidateSnapshot": str(candidate), "approvedChangeManifest": str(approved_path), "summary": summary}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
