"""Download (or verify a local copy of) the public Chronos-3 Mini checkpoint, pinned to a commit, with hashes.

Two modes:
  python fetch_weights.py --out DIR [--revision COMMIT_OR_BRANCH]
      Resolves the revision to a full commit sha, downloads every file of amazon/chronos-3-mini at that commit,
      and checks each file against the Hub's own metadata: SHA-256 for LFS files (weights), git blob SHA-1 for
      the rest. Fails closed on any mismatch or on a license outside --allowed-licenses.
  python fetch_weights.py --verify-only DIR --manifest MANIFEST.json
      Re-hashes a local copy (e.g. transferred to an air-gapped machine) against a manifest written earlier.

Writes DIR/MANIFEST.chronos3-mini.json. Exit code 0 = verified, 2 = verification/licence failure.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

REPO_ID = "amazon/chronos-3-mini"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def git_blob_sha1(path: Path) -> str:
    data = path.read_bytes()
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def download(out: Path, revision: str, allowed_licenses: set[str]) -> int:
    from huggingface_hub import HfApi, snapshot_download
    import huggingface_hub

    api = HfApi()
    info = api.model_info(REPO_ID, revision=revision, files_metadata=True)
    commit = info.sha
    card = info.card_data.to_dict() if info.card_data else {}
    license_id = str(card.get("license", "UNKNOWN")).lower()
    print(f"[fetch] repo={REPO_ID} requested_revision={revision} resolved_commit={commit} license={license_id}")
    if license_id not in allowed_licenses:
        print(f"[fetch] STOP: license {license_id!r} not in allowed {sorted(allowed_licenses)}", file=sys.stderr)
        return 2

    t0 = time.perf_counter()
    local = Path(snapshot_download(REPO_ID, revision=commit, local_dir=out))
    elapsed = time.perf_counter() - t0

    files, ok = [], True
    for s in info.siblings:
        p = local / s.rfilename
        entry = {"path": s.rfilename, "size": s.size, "present": p.exists()}
        if not p.exists():
            ok = False
        elif s.lfs is not None:
            entry["sha256_expected"] = s.lfs.sha256
            entry["sha256_actual"] = sha256_file(p)
            entry["match"] = entry["sha256_expected"] == entry["sha256_actual"]
        else:
            entry["sha256_actual"] = sha256_file(p)
            entry["git_blob_sha1_expected"] = s.blob_id
            entry["git_blob_sha1_actual"] = git_blob_sha1(p)
            entry["match"] = entry["git_blob_sha1_expected"] == entry["git_blob_sha1_actual"]
        ok &= bool(entry.get("match", False))
        files.append(entry)
        print(f"[fetch] {'OK ' if entry.get('match') else 'BAD'} {s.rfilename} {entry.get('sha256_actual', '')}")

    manifest = {
        "repo_id": REPO_ID, "requested_revision": revision, "commit": commit, "license": license_id,
        "card_data": card, "download_seconds": round(elapsed, 2), "huggingface_hub": huggingface_hub.__version__,
        "files": files, "all_verified": ok,
    }
    (local / "MANIFEST.chronos3-mini.json").write_text(json.dumps(manifest, indent=2, default=str))
    print(f"[fetch] all_verified={ok} manifest={local / 'MANIFEST.chronos3-mini.json'}")
    return 0 if ok else 2


def verify_only(local: Path, manifest_path: Path) -> int:
    manifest = json.loads(manifest_path.read_text())
    ok = True
    for f in manifest["files"]:
        p = local / f["path"]
        actual = sha256_file(p) if p.exists() else None
        match = actual == f.get("sha256_actual")
        ok &= match
        print(f"[verify] {'OK ' if match else 'BAD'} {f['path']} {actual}")
    print(f"[verify] commit={manifest['commit']} all_verified={ok}")
    return 0 if ok else 2


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path)
    ap.add_argument("--revision", default="main", help="branch, tag or commit; resolved and pinned to a commit")
    ap.add_argument("--allowed-licenses", default="apache-2.0")
    ap.add_argument("--verify-only", type=Path)
    ap.add_argument("--manifest", type=Path)
    a = ap.parse_args()
    if a.verify_only:
        sys.exit(verify_only(a.verify_only, a.manifest or a.verify_only / "MANIFEST.chronos3-mini.json"))
    if not a.out:
        ap.error("--out is required")
    sys.exit(download(a.out, a.revision, {x.strip().lower() for x in a.allowed_licenses.split(",")}))


if __name__ == "__main__":
    main()
