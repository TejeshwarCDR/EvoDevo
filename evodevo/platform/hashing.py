"""Line-ending-independent content hashes (Amendment 3, F2 item 3). Standard library only.

A Windows checkout with ``core.autocrlf=true`` turns every LF into CRLF. A hash
of the raw bytes of such a file differs from the Linux one although the
content is the same. Every file hash that derive, check and the launch gate
compare therefore goes through :func:`file_sha256`: text files (by suffix)
are hashed with CRLF normalised to LF, every other file byte for byte.

For a file that contains no CRLF, which is every file in this repository's
index (``.gitattributes`` forces LF), the result is exactly
``hashlib.sha256(path.read_bytes())``, so no recorded hash changes.

Lone CR bytes are left alone: only the CRLF pair is a line ending here.
"""
from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path, PurePosixPath

# Hashed as text; .gitattributes forces every one of them to LF (F8b N2: the same list in both places).
TEXT_SUFFIXES = frozenset({".py", ".yaml", ".json", ".md", ".sh", ".ps1", ".yml", ".jsonl", ".txt"})
LF_FORCED_PATTERNS = ("*.py", "*.yaml", "*.json", "*.md", "*.sh", "*.ps1", "*.yml", "*.jsonl", "*.txt")
_BLOCK = 1024 * 1024


def is_text_path(path) -> bool:
    return PurePosixPath(str(path).replace("\\", "/")).suffix.lower() in TEXT_SUFFIXES


def normalize_newlines(data: bytes) -> bytes:
    return data.replace(b"\r\n", b"\n")


def bytes_sha256(data: bytes, *, text: bool = True) -> str:
    return hashlib.sha256(normalize_newlines(data) if text else data).hexdigest()


def file_sha256(path, *, text: bool | None = None) -> str:
    """sha256 of ``path``; CRLF -> LF first when ``text`` (default: by suffix)."""
    text = is_text_path(path) if text is None else text
    digest = hashlib.sha256()
    carry = b""
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(_BLOCK), b""):
            if not text:
                digest.update(block)
                continue
            block = carry + block
            # A CR at the end of a block may be the first half of a CRLF.
            carry = b"\r" if block.endswith(b"\r") else b""
            if carry:
                block = block[:-1]
            digest.update(normalize_newlines(block))
    digest.update(carry)
    return digest.hexdigest()


def has_crlf(path) -> bool:
    with Path(path).open("rb") as handle:
        tail = b""
        for block in iter(lambda: handle.read(_BLOCK), b""):
            if b"\r\n" in tail + block:
                return True
            tail = block[-1:]
    return False


def tracked_crlf_files(repo, patterns=LF_FORCED_PATTERNS) -> list[str]:
    """Tracked files matching ``patterns`` whose working-tree copy contains CRLF.

    Raises :class:`OSError` or :class:`subprocess.SubprocessError` when git cannot list them."""
    result = subprocess.run(["git", "ls-files", "-z", "--", *patterns], cwd=str(repo), capture_output=True,
                            timeout=60, check=True)
    found = []
    for name in sorted(filter(None, result.stdout.decode("utf-8", "surrogateescape").split("\0"))):
        path = Path(repo) / name
        try:
            if path.is_file() and has_crlf(path):
                found.append(name)
        except OSError:
            continue
    return found
