#!/usr/bin/env python3
"""Sanitize a committed Git tree and publish its double-blind ZIP and checksum."""

import argparse
import hashlib
import os
import re
import stat
import subprocess
import tarfile
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from _privacy import IDENTITY_FIELDS, SECRET_FIELDS, private_pattern

ROOT = Path(__file__).resolve().parents[2]
IDENTITY_BLOCK = re.compile(
    rb"(?ms)^<!-- identity:begin -->[^\S\r\n]*\r?\n.*?^<!-- identity:end -->[^\S\r\n]*(?:\r?\n|$)"
)
IDENTITY_MARKER = re.compile(rb"<!-- identity:(?:begin|end) -->")


def main():
    """Build the anonymous export ZIP of a committed ref and scan it for private terms."""
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="example:\n  python scripts/release/make_anonymous_export.py release",
    )
    parser.add_argument("ref", help="committed Git ref to export, for example release")
    parser.add_argument(
        "--config",
        type=Path,
        default=ROOT / "release.local.yaml",
        help="private term list (default: release.local.yaml; see release.local.yaml.example)",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=ROOT.parent / "release_artifacts",
        help="output directory (default: ../release_artifacts)",
    )
    args = parser.parse_args()
    pattern = private_pattern(args.config, IDENTITY_FIELDS + SECRET_FIELDS)
    if pattern is None:
        raise SystemExit("The private configuration must contain redaction terms.")
    commit = subprocess.check_output(
        ["git", "rev-parse", "--verify", "--end-of-options", args.ref + "^{commit}"], cwd=ROOT, text=True
    ).strip()
    label = re.sub(r"[^A-Za-z0-9._-]", "-", args.ref)
    filename = f"evodevo-anon-{label}.zip"
    args.out.mkdir(parents=True, exist_ok=True)
    destinations = [args.out / filename, args.out / (filename + ".sha256")]
    if any(path.exists() or path.is_symlink() for path in destinations):
        raise SystemExit("Export already exists. Choose a new output directory.")
    redactions = 0
    with TemporaryDirectory(dir=args.out, prefix=".anonymous-") as temp:
        stage = Path(temp)
        zip_path = stage / filename
        seen = set()
        with subprocess.Popen(["git", "archive", "--format=tar", commit], cwd=ROOT, stdout=subprocess.PIPE) as git:
            with (
                tarfile.open(fileobj=git.stdout, mode="r|") as source,
                ZipFile(zip_path, "w", ZIP_DEFLATED, compresslevel=6) as output,
            ):
                for member in source:
                    if member.isdir() or member.name in {"CITATION.cff", "AUTHORS.md"}:
                        continue
                    original = PurePosixPath(member.name)
                    if original.is_absolute() or ".." in original.parts or ".git" in original.parts:
                        raise SystemExit("Unsafe path in Git archive.")
                    if not member.isfile():
                        raise SystemExit("The Git archive contains an unsupported file type.")
                    name = pattern.sub(b"REDACTED", member.name.encode()).decode()
                    if name in seen:
                        raise SystemExit("Filename collision after redaction.")
                    seen.add(name)
                    with source.extractfile(member) as stream:
                        body = stream.read()
                    if original.suffix.lower() in {".md", ".html", ".rst", ".txt"}:
                        body = IDENTITY_BLOCK.sub(b"", body)
                        if IDENTITY_MARKER.search(body):
                            raise SystemExit("Unmatched identity block markers in Git archive.")
                    if pattern.search(body):
                        try:
                            body.decode("utf-8")
                        except UnicodeDecodeError as error:
                            raise SystemExit("Private terms found in a binary file. Export refused.") from error
                        body, hits = pattern.subn(b"REDACTED", body)
                        redactions += hits
                    info = ZipInfo(name)
                    info.create_system = 3
                    info.external_attr = (stat.S_IFREG | member.mode) << 16
                    info.compress_type = ZIP_DEFLATED
                    output.writestr(info, body)
            # Git may have padding after tar's end marker. Drain it before waiting.
            while git.stdout.read(1024 * 64):
                pass
            if git.wait():
                raise SystemExit("Could not archive the selected ref.")
        with ZipFile(zip_path) as output:
            for member in output.infolist():
                if pattern.search(member.filename.encode()) or pattern.search(output.read(member)):
                    raise SystemExit("Private terms remain in export. Export refused.")
        digest = hashlib.sha256()
        with zip_path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        checksum = stage / (filename + ".sha256")
        checksum.write_text(f"{digest.hexdigest()}  {filename}\n", encoding="ascii")
        for path, destination in zip((zip_path, checksum), destinations, strict=True):
            os.link(path, destination)
    print(f"{filename}: {len(seen)} files, {redactions} text replacements; export scan 0 hits.")
    print(f"SHA-256 {digest.hexdigest()}")


if __name__ == "__main__":
    main()
