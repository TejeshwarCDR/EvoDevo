"""Provenance and deterministic JSON for Amendment 3 tools.

F2: file hashes are line-ending independent (CRLF -> LF for text files, see
evodevo.platform.hashing), path keys use "/" on every platform and sort by
their parts (the order POSIX ``sorted(Path)`` gives), and JSON is written
atomically as UTF-8 with LF line endings. On a Linux or macOS checkout
every value is the one this module produced before F2.
"""
from __future__ import annotations

import json
from pathlib import Path, PurePosixPath
import subprocess

from evodevo.platform import files as platform_files
from evodevo.platform.hashing import file_sha256

ROOT = Path(__file__).resolve().parents[2]


def sha256(path):
    """Content hash: text files with CRLF normalised to LF, other files byte for byte."""
    return file_sha256(path)


def posix(path) -> str:
    """``path`` as text with "/" separators (unchanged on POSIX)."""
    return Path(path).as_posix()


def posix_key(path):
    """Sort key giving POSIX ``sorted(Path)`` order on every platform (case-sensitive parts)."""
    return PurePosixPath(posix(path)).parts


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    platform_files.atomic_write_text(path, json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n")


def provenance(paths):
    return {"commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
            "inputs": {posix(Path(p).relative_to(ROOT)): sha256(p) for p in sorted(map(Path, paths), key=posix_key)}}
