"""Review known duplicate groups and send verified extra originals to macOS Trash."""

import hashlib
import json
import os
from pathlib import Path
import secrets
import stat
import subprocess
import sys

from common import load

REVIEW_TOKEN = secrets.token_urlsafe(32)
SWIFT_TRASH = """
import Foundation
let source = URL(fileURLWithPath: CommandLine.arguments[1])
do {
    try FileManager.default.trashItem(at: source, resultingItemURL: nil)
} catch {
    FileHandle.standardError.write(Data(error.localizedDescription.utf8))
    exit(1)
}
"""


def review_duplicates(data):
    source = load(os.path.join(data, "source.json"), {}).get("source")
    inventory = {r["id"]: r for r in load(os.path.join(data, "inventory.json"), [])}
    groups = load(os.path.join(data, "dupes.json"), [])
    keepers = {g["keep"] for g in groups}
    rows = []
    if source:
        for group in groups:
            keep = inventory.get(group["keep"])
            if not keep:
                continue
            # Similarity can connect several exact-content sets in one group.
            # Preserve one recorded keeper per hash even if it is not the
            # representative selected by the similarity pass.
            by_hash = {keep["sha256"]: keep}
            for identity in group["dupes"]:
                item = inventory.get(identity)
                if item:
                    by_hash.setdefault(item["sha256"], item)
            for identity in group["dupes"]:
                item = inventory.get(identity)
                if not item or identity in keepers or not Path(item["path"]).is_file():
                    continue
                exact_keeper = by_hash[item["sha256"]]
                exact = bool(item["sha256"]) and exact_keeper["id"] != identity
                representative = exact_keeper if exact else keep
                if not Path(representative["path"]).is_file():
                    continue
                rows.append({
                    "id": identity, "keep_id": representative["id"], "path": item["path"],
                    "keep_path": representative["path"], "bytes": item["bytes"], "exact": exact,
                    "digest": item["sha256"],
                })
    version = hashlib.sha256(json.dumps([source, rows], sort_keys=True).encode()).hexdigest()
    return {"source": source, "rows": rows, "version": version, "token": REVIEW_TOKEN,
            "trash_supported": sys.platform == "darwin"}


def fingerprint(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def checked_file(root, value):
    path = Path(value)
    if root not in path.parents or path.resolve(strict=True) != path:
        raise ValueError("A file has moved or is outside the scanned folder.")
    info = path.lstat()
    if info.st_dev != root.stat().st_dev or not stat.S_ISREG(info.st_mode):
        raise ValueError("A file is no longer a regular file on the scanned volume.")
    return path, info


def verify(path, info, expected):
    with path.open("rb") as file:
        if fingerprint(os.fstat(file.fileno())) != fingerprint(info):
            raise ValueError("A file changed before verification.")
        digest = hashlib.sha256()
        while chunk := file.read(2 * 1024**2):
            digest.update(chunk)
        if digest.hexdigest() != expected or fingerprint(os.fstat(file.fileno())) != fingerprint(info):
            raise ValueError("A file no longer matches the recorded hash.")


def trash_one(root, row):
    keep, keep_info = checked_file(root, row["keep_path"])
    extra, extra_info = checked_file(root, row["path"])
    if keep_info.st_ino == extra_info.st_ino or keep_info.st_size != extra_info.st_size:
        raise ValueError("These paths no longer identify separate matching files.")
    for path, info in ((keep, keep_info), (extra, extra_info)):
        verify(path, info, row["digest"])
    for path, info in ((keep, keep_info), (extra, extra_info)):
        if fingerprint(checked_file(root, path)[1]) != fingerprint(info):
            raise ValueError("A file changed after verification.")
    result = subprocess.run(["/usr/bin/swift", "-", str(extra)], input=SWIFT_TRASH,
                            text=True, capture_output=True, timeout=120)
    if result.returncode:
        raise ValueError(result.stderr.strip() or "macOS could not move this file to Trash.")
    if os.path.lexists(extra):
        raise ValueError("The original is still present. Check Finder and try again.")


def trash_selection(data, body):
    if not isinstance(body, dict):
        raise ValueError("Invalid selection.")
    if body.get("confirm") != "TRASH EXTRA COPIES":
        raise ValueError("Type TRASH EXTRA COPIES in the dashboard to confirm.")
    ids = body.get("ids")
    if not isinstance(ids, list) or not 1 <= len(ids) <= 100 or any(type(i) is not int for i in ids):
        raise ValueError("Select between 1 and 100 exact copies.")
    review = review_duplicates(data)
    if not review["trash_supported"]:
        raise ValueError("Move to Trash requires macOS.")
    if body.get("version") != review["version"]:
        raise ValueError("The list changed. Reopen the duplicate review.")
    eligible = {r["id"]: r for r in review["rows"] if r["exact"]}
    if not set(ids) <= eligible.keys():
        raise ValueError("Select only listed exact extra copies.")
    root = Path(review["source"])
    if not root.is_dir() or root.resolve() != root:
        raise ValueError("Reconnect the drive and reopen the duplicate review.")
    moved, failed = [], []
    for i in dict.fromkeys(ids):
        row = eligible[i]
        try:
            trash_one(root, row)
            moved.append(i)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            failed.append({"id": i, "name": Path(row["path"]).name, "error": str(exc)})
    return {"moved": moved, "failed": failed}
