#!/usr/bin/env python3
"""Build a split, checksummed ZIP of the analysis inputs, or preview its exact size."""

import argparse
import hashlib
import json
import os
import re
from contextlib import nullcontext
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from _privacy import SECRET_FIELDS, private_pattern

ROOT = Path(__file__).resolve().parents[2]
MAX_PART = 1_900_000_000
BLOCK = 1024 * 1024
NAME = "evodevo-data.zip"
REPORTS = {
    "manifest.json",
    "manifest.sha256",
    "mirror_checksums.json",
    "journal.jsonl",
    "run_log.jsonl",
    "generation_log.jsonl",
    "run_final.json",
    "run_meta.json",
    "reeval.jsonl",
    "robustness.jsonl",
    "plan.json",
    "plan.yaml",
    "plan.yml",
    "phase_metrics.json",
    "runtime_config.json",
}
RECORD_DIRS = {"plans", "reeval", "robustness", "champions", "capacity", "milestones"}
RECORD_TYPES = {".json", ".jsonl", ".yaml", ".yml", ".csv", ".tsv", ".txt", ".sha256", ".md", ".log"}
VIDEOS = {".mp4", ".mov", ".avi", ".mkv", ".webm", ".gif", ".m4v"}
PRIVATE_FILES = {"alerts.jsonl", "transcript.log", "release.local.yaml"}


def is_included(relative: PurePosixPath, size: int) -> bool:
    """Return True when a campaign file belongs in the data package (size and type rules)."""
    name = relative.name.lower()
    suffix = relative.suffix.lower()
    parts = {part.lower() for part in relative.parts}
    if (
        name in PRIVATE_FILES
        or name.startswith("campaign.local")
        or suffix in VIDEOS
        or parts & {"policies", "policy", "videos"}
        or name.startswith("policy")
    ):
        return False
    if "checkpoint" in parts or "checkpoints" in parts or name.startswith("checkpoint"):
        return size <= 1_000_000
    stem = relative.stem.lower()
    return (
        name in REPORTS
        or suffix in RECORD_TYPES
        and (
            bool(parts & RECORD_DIRS)
            or any(word in stem for word in ("champion", "capacity", "reeval", "robustness", "plan"))
        )
    )


def files_below(root: Path):
    """Yield every file below ``root`` in sorted order, skipping hidden and excluded folders."""
    for directory, directories, filenames in os.walk(root):
        directories[:] = sorted(
            name
            for name in directories
            if not name.startswith(".")
            and not (Path(directory) / name).is_symlink()
            and name.lower() not in {"policies", "policy", "videos"}
        )
        for name in sorted(filenames):
            file = Path(directory, name)
            if not name.startswith(".") and not file.is_symlink() and file.is_file():
                yield file, PurePosixPath(file.relative_to(root).as_posix())


def campaign_files(root: Path):
    """Yield the package entries of one campaign root after checking its identifier."""
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    campaign = manifest.get("campaign_id")
    if not isinstance(campaign, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", campaign):
        raise ValueError("Invalid campaign identifier.")
    prefix = PurePosixPath("results", "campaign", campaign)
    files = {rel: file for file, rel in files_below(root) if is_included(rel, file.stat().st_size)}
    mirror = root / "mirror_checksums.json"
    exclusions = set()
    if mirror.is_file() and not mirror.is_symlink():
        recorded = json.loads(mirror.read_text(encoding="utf-8"))["checksums"]
        for name in recorded:
            path = PurePosixPath(name)
            if path.is_absolute() or ".." in path.parts or "\n" in name or "\r" in name:
                raise ValueError("Unsafe mirror-checksum path.")
            if path not in files:
                if not (root / path).is_file() and is_included(path, 1_000_001):
                    raise ValueError("A required mirror record is missing from its campaign root.")
                exclusions.add(name)
    previous = root / "TRANSFER_EXCLUDES.txt"
    if previous.is_file() and not previous.is_symlink():
        for line in previous.read_text(encoding="utf-8").splitlines():
            name = line.strip()
            if name and not name.startswith("#") and PurePosixPath(name) not in files:
                path = PurePosixPath(name)
                if path.is_absolute() or ".." in path.parts:
                    raise ValueError("Unsafe existing transfer exclusion.")
                exclusions.add(name)
    for rel, file in files.items():
        yield prefix / rel, file
    yield prefix / "TRANSFER_EXCLUDES.txt", ("".join(f"{name}\n" for name in sorted(exclusions))).encode()


def grid_files(root: Path):
    """Yield the package entries of the E5 grid-study root."""
    names = tuple(sorted(root.glob("grid_*.json")))
    if not names or not (root / "grid_5.json").is_file():
        raise ValueError("The E5 grid root does not contain the grid records.")
    for file in names:
        if file.is_file() and not file.is_symlink():
            yield PurePosixPath("results", "a3", "grid_study", file.name), file


def add_record(archive, name, source, pattern):
    """Add one record to the archive after scanning its name and bytes; return its size."""
    if pattern and pattern.search(str(name).encode()):
        raise ValueError("A private value appears in an archive path.")
    if isinstance(source, bytes):
        if pattern and pattern.search(source):
            raise ValueError("A private value appears in a transfer record.")
        archive.writestr(str(name), source)
        return len(source)
    total = 0
    tail = b""
    with source.open("rb") as stream, archive.open(str(name), "w", force_zip64=True) as target:
        for block in iter(lambda: stream.read(BLOCK), b""):
            if pattern:
                sample = tail + block
                if pattern.search(sample):
                    raise ValueError("A private value appears in an included record.")
                tail = sample[-len(pattern.pattern) :]
            target.write(block)
            total += len(block)
    return total


def part_name(number):
    """Return the file name of numbered package part ``number``."""
    return f"{NAME}.part{number:04d}"


def publish(zip_path, out, sizes):
    """Split the ZIP into parts, write the SHA-256 manifest and move both into ``out``."""
    with TemporaryDirectory(dir=out, prefix=".data-package-") as temp:
        stage = Path(temp)
        manifest = stage / "evodevo-data.sha256"
        entries = []
        with zip_path.open("rb") as source:
            for number, size in enumerate(sizes, 1):
                name = part_name(number)
                remaining = size
                digest = hashlib.sha256()
                with (stage / name).open("wb") as part:
                    while remaining:
                        block = source.read(min(BLOCK, remaining))
                        if not block:
                            raise ValueError("Archive changed while splitting.")
                        part.write(block)
                        digest.update(block)
                        remaining -= len(block)
                entries.append(f"{digest.hexdigest()}  {name}\n")
        manifest.write_text("".join(entries), encoding="ascii")
        destinations = [path for path in stage.iterdir() if path != manifest] + [manifest]
        if any((out / path.name).exists() or (out / path.name).is_symlink() for path in destinations):
            raise ValueError("Data package already exists. Choose a new output directory.")
        for path in destinations:
            path.rename(out / path.name)


class SizeCounter:
    """Seekable ZIP target that tracks length without storing compressed bytes."""

    def __init__(self):
        self.position = 0
        self.size = 0

    def tell(self):
        """Return the current write position."""
        return self.position

    def seek(self, offset):
        """Move the write position and return it."""
        self.position = offset
        return self.position

    def write(self, data):
        """Count ``data`` as written and return its length."""
        self.position += len(data)
        self.size = max(self.position, self.size)
        return len(data)

    def flush(self):
        """Do nothing; nothing is buffered."""
        pass


def build_archive(destination, entries, pattern):
    """Write every entry into a deflated ZIP at ``destination`` and return the total input size."""
    with ZipFile(destination, "w", ZIP_DEFLATED, compresslevel=6) as archive:
        return sum(add_record(archive, name, stream, pattern) for name, stream in sorted(entries))


def main():
    """Preview or build the data package and return an exit code."""
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="example:\n  python scripts/release/make_data_package.py --dry-run \\\n"
        "    --campaign results/campaign/20260930T044002Z --campaign results/campaign/a2-production \\\n"
        "    --grid-study results/a3/grid_study",
    )
    parser.add_argument("--campaign", action="append", type=Path, default=[], help="repeat for each campaign root")
    parser.add_argument("--grid-study", type=Path, help="E5 grid-study root")
    parser.add_argument(
        "--config",
        type=Path,
        default=ROOT / "release.local.yaml",
        help="private term list used by the secret scan (default: release.local.yaml)",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=ROOT.parent / "release_artifacts",
        help="output directory for the parts and manifest (default: ../release_artifacts)",
    )
    parser.add_argument("--dry-run", action="store_true", help="measure the exact ZIP size without writing an artifact")
    args = parser.parse_args()
    if not args.campaign and args.grid_study is None:
        parser.error("Provide at least one campaign or grid-study root.")
    pattern = private_pattern(args.config, SECRET_FIELDS)
    try:
        entries = [pair for root in args.campaign for pair in campaign_files(root)]
        if args.grid_study:
            entries.extend(grid_files(args.grid_study))
        names = {name for name, _ in entries}
        if len(names) != len(entries):
            raise ValueError("Duplicate archive record.")
        workspace = nullcontext() if args.dry_run else TemporaryDirectory(prefix="evodevo-data-")
        with workspace as temp:
            target = SizeCounter() if args.dry_run else Path(temp) / NAME
            raw = build_archive(target, entries, pattern)
            size = target.size if args.dry_run else target.stat().st_size
            count, remainder = divmod(size, MAX_PART)
            sizes = [MAX_PART] * count + ([remainder] if remainder else [])
            if not args.dry_run:
                args.out.mkdir(parents=True, exist_ok=True)
                publish(target, args.out, sizes)
            mode = "DRY RUN" if args.dry_run else "PUBLISHED"
            print(f"{mode}: {len(entries)} records, {raw:,} source bytes, {size:,} ZIP bytes, {len(sizes)} part(s).")
            for number, length in enumerate(sizes, 1):
                print(f"{part_name(number)}: {length:,} bytes")
            print("Included-record scan: 0 hits.")
    except (OSError, UnicodeError, json.JSONDecodeError, KeyError, TypeError) as error:
        raise SystemExit("Could not read an input record or write the data package.") from error
    except ValueError as error:
        raise SystemExit(str(error)) from error


if __name__ == "__main__":
    main()
