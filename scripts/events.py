"""Export an AI media index and plan or apply same-volume event organization."""

import argparse
import ctypes
from datetime import datetime, timezone
import errno
from functools import lru_cache
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unicodedata
from zoneinfo import ZoneInfo

from common import DATA, WORK
from duplicate_trash import checked_file, verify


def read(path):
    return json.loads(Path(path).read_text())


def write(path, data):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as output:
        try:
            json.dump(data, output, ensure_ascii=False, indent=2)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
            os.replace(output.name, path)
        finally:
            Path(output.name).unlink(missing_ok=True)


def capture_time(item, zone):
    if item.get("capture"):
        try:
            value = datetime.fromisoformat(item["capture"])
        except ValueError:
            value = None
        if value:
            return value.astimezone(zone or timezone.utc) if value.tzinfo else value
    if item.get("taken"):
        return datetime.fromtimestamp(item["taken"], zone or timezone.utc)
    return None


def organized_folder(relative):
    return relative.parts[0] == "all" and (
        (len(relative.parts) == 4 and re.fullmatch(r"\d{4}-\d{2}", relative.parts[1]))
        or relative.parts[1:-1] == ("Undated",)
    )


def safe_event(value):
    return isinstance(value, str) and bool(value) and value == value.strip(" .") and not re.search(
        r'[<>:"/\\|?*\x00-\x1f]', value
    )


def build(root, inventory, annotations, zone, plan_moves=False):
    index, moves, skipped = [], [], []
    directory_entries = {}
    for item in inventory:
        source = Path(item["path"])
        relative = source.relative_to(root)
        date = capture_time(item, zone)
        existing = None
        if organized_folder(relative):
            existing = re.fullmatch(r"(\d{4}-\d{2}-\d{2})(?: - (.+))?", relative.parent.name)
        day = date.date().isoformat() if date else existing[1] if existing else None
        annotation = annotations.get(str(item["id"]), {})
        event = annotation.get("event", existing[2] if existing else None)
        if event is not None and not safe_event(event):
            raise ValueError(f"Invalid event name for media {item['id']}: {event!r}")
        folder = Path("all") / "Undated"
        if day:
            folder = Path("all") / day[:7] / (f"{day} - {event}" if event else day)
        target = relative if organized_folder(relative) else folder / relative.name
        index.append({
            "id": item["id"], "path": relative.as_posix(), "kind": item["kind"],
            "sha256": item["sha256"], "bytes": item["bytes"],
            "capture_date": day, "capture_time": date.isoformat() if date else None,
            "event": event, "collection": annotation.get("collection"), "location": annotation.get("location"),
            "caption": annotation.get("caption"), "tags": annotation.get("tags", []),
            "width": item.get("w"), "height": item.get("h"), "duration_seconds": item.get("duration"),
            "preview": f"thumbs/{item['id']}.jpg",
            "preview_error": item.get("error"),
            "preview_partial": item.get("preview_partial", False),
        })
        if not plan_moves or relative == target:
            continue
        # Keep sidecars and same-stem media together for manual review.
        parent = source.parent
        if parent not in directory_entries:
            directory_entries[parent] = {}
            for entry in parent.iterdir():
                stem = entry.name.removeprefix("._").split(".")[0]
                directory_entries[parent].setdefault(stem.casefold(), []).append(entry)
        stem = source.name.split(".")[0].casefold()
        if len(directory_entries[parent].get(stem, [])) > 1 or item.get("error"):
            skipped.append({"path": relative.as_posix(), "reason": "Companion file or unreadable media"})
            continue
        moves.append({"from": relative.as_posix(), "to": target.as_posix(), "sha256": item["sha256"]})
    return index, moves, skipped


def write_index(root, media):
    Path(WORK).mkdir(exist_ok=True)
    path = Path(WORK) / "media-index.json"
    write(path, {"version": 1, "source": str(root), "preview_root": DATA, "media": media})
    return path


def folded(path):
    return unicodedata.normalize("NFC", str(path)).casefold()


@lru_cache(maxsize=1)
def macos_move_helper():
    directory = tempfile.TemporaryDirectory(prefix="photo-sorter-move-")
    executable = Path(directory.name) / "move"
    result = subprocess.run(["/usr/bin/swiftc", "-module-cache-path", str(Path(directory.name) / "modules"),
                             str(Path(__file__).with_name("move.swift")),
                             "-o", str(executable)], capture_output=True, text=True)
    if result.returncode:
        directory.cleanup()
        raise ValueError(result.stderr.strip() or "The macOS move helper could not be built.")
    return directory, executable


def exclusive_rename():
    library = ctypes.CDLL(None, use_errno=True)
    if sys.platform == "darwin":
        native = library.renamex_np
        native.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
    else:
        raise ValueError("In-place organization currently requires macOS.")

    def rename(source, target):
        if native(os.fsencode(source), os.fsencode(target), 4):  # RENAME_EXCL
            error = ctypes.get_errno()
            if error in (errno.ENOTSUP, errno.EOPNOTSUPP):
                _, executable = macos_move_helper()  # ExFAT does not implement RENAME_EXCL.
                result = subprocess.run([executable, source, target], capture_output=True, text=True)
                if not result.returncode:
                    return
                raise ValueError(result.stderr.strip() or f"Could not move {source} to {target}.")
            raise OSError(error, os.strerror(error), str(target))

    return rename


def apply(root, moves, inventory):
    rename = exclusive_rename()
    reserved = set()
    pending, paths = [], {}
    for move in moves:
        relative, destination = (Path(move[key]) for key in ("from", "to"))
        if (any(p.is_absolute() or ".." in p.parts or not p.parts for p in (relative, destination))
                or not organized_folder(destination) or relative.name != destination.name
                or relative == destination):
            raise ValueError(f"Invalid move in plan: {move}")
        source, target = root / relative, root / destination
        if source in paths or folded(target) in reserved:
            raise ValueError(f"Duplicate source or destination: {move}")
        paths[source] = target
        reserved.add(folded(target))
        if target.parent.resolve() != target.parent:
            raise ValueError(f"Unexpected link in destination: {target.parent}")
        if os.path.lexists(source):
            if os.path.lexists(target):
                raise FileExistsError(target)
            pending.append((source, target, move["sha256"]))
            current = source
        else:
            current = target  # Resume only when the recorded bytes are already at the destination.
        path, info = checked_file(root, str(current))
        verify(path, info, move["sha256"])

    recorded = {Path(item["path"]): item["sha256"] for item in inventory}
    for move, (source, target) in zip(moves, paths.items()):
        if recorded.get(source, recorded.get(target)) != move["sha256"]:
            raise ValueError(f"Move no longer matches the current inventory: {source}")
    for source, target, _ in pending:
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.parent.resolve() != target.parent or target.parent.stat().st_dev != root.stat().st_dev:
            raise ValueError(f"Destination is outside the source volume: {target.parent}")

    moved = []
    try:
        for source, target, digest in pending:
            path, info = checked_file(root, str(source))
            verify(path, info, digest)
            if target.parent.resolve() != target.parent or target.parent.stat().st_dev != info.st_dev:
                raise ValueError(f"Destination changed: {target.parent}")
            rename(source, target)
            moved.append((source, target))
            path, info = checked_file(root, str(target))
            verify(path, info, digest)
    except BaseException:
        for source, target in reversed(moved):
            rename(target, source)
        raise

    for item in inventory:
        source = Path(item["path"])
        if source in paths:
            item["path"] = str(paths[source])
    write(Path(DATA) / "inventory.json", inventory)
    index_path = Path(WORK) / "media-index.json"
    if index_path.exists():
        index = read(index_path)
        if index["source"] == str(root):
            for item in index["media"]:
                source = root / item["path"]
                if source in paths and recorded.get(source) == item["sha256"]:
                    item["path"] = paths[source].relative_to(root).as_posix()
            write(index_path, index)
    print(f"Moved {len(moved)} files and verified {len(paths)} planned destinations.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("index", "plan", "apply"))
    parser.add_argument("--annotations", type=Path, help="JSON keyed by scan ID with event, caption and tags")
    parser.add_argument("--timezone", help="IANA timezone for timestamps that have an offset")
    parser.add_argument("--plan", type=Path, default=Path(WORK) / "event-plan.json")
    args = parser.parse_args()
    source = read(Path(DATA) / "source.json")
    root = Path(source["source"])
    if not root.is_dir() or root.resolve() != root:
        raise ValueError("Reconnect the source or scan it by its canonical path.")
    inventory = read(Path(DATA) / "inventory.json")
    if args.action in ("plan", "apply") and (source.get("limit") or source.get("sorted")):
        raise ValueError("Scan the full source in a clean dashboard session before organizing.")
    if args.action == "apply":
        plan = read(args.plan)
        if plan["source"] != str(root):
            raise ValueError("Plan belongs to a different source.")
        apply(root, plan["moves"], inventory)
        return
    annotations = read(args.annotations) if args.annotations else {}
    zone = ZoneInfo(args.timezone) if args.timezone else None
    media, moves, skipped = build(root, inventory, annotations, zone, plan_moves=args.action == "plan")
    path = write_index(root, media)
    print(f"Indexed {len(media)} items in {path}")
    if args.action == "plan":
        with args.plan.open("x") as output:
            json.dump({"source": str(root), "moves": moves, "skipped": skipped},
                      output, ensure_ascii=False, indent=2)
        print(f"Planned {len(moves)} moves in {args.plan}. Left {len(skipped)} for manual review.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError) as exc:
        sys.exit(str(exc))
