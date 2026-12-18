"""Check local links and anchors in the repository's tracked Markdown files.

Every relative link must point at a tracked file or directory, and every
``#anchor`` must match a heading (GitHub slug rules) or an explicit
``<a id>``/``<a name>`` in the target file. External ``http(s)`` and
``mailto`` links are not fetched.

Frozen records (registration documents and archived results) are scanned
only with ``--include-frozen``; their bytes must not change, so their broken
links are reported, not fixed.

Example:
    python scripts/ci/check_links.py
    python scripts/ci/check_links.py README.md docs/README.md --verbose
"""

from __future__ import annotations

import argparse
import os
import posixpath
import re
import subprocess
import sys
import unicodedata
from functools import cache
from pathlib import Path
from urllib.parse import unquote

REPO = Path(__file__).resolve().parents[2]

# Paths whose bytes are frozen by the release rules (see CONTRIBUTING.md).
FROZEN_PREFIXES = (
    "results/",
    "external/",
    "docs/campaign_prep/",
    "docs/decisions.md",
    "docs/final_decisions.md",
    "docs/analysis-protocol.md",
    "evodevo/core/",
    "evodevo/encoders/",
    "evodevo/morphology/",
    "evodevo/evaluation/",
    "evodevo/evolution/",
    "evodevo/campaign/",
    "evodevo/experiments/",
)

LINK = re.compile(r"(?<!\\)!?\[(?:[^\[\]]|\[[^\]]*\])*\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
REFERENCE = re.compile(r"^\s{0,3}\[[^\]]+\]:\s*<?(\S+?)>?(?:\s+.*)?$", re.M)
HTML_LINK = re.compile(r"<(?:a|img)\s[^>]*?(?:href|src)=\"([^\"]+)\"", re.I)
HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$", re.M)
EXPLICIT_ANCHOR = re.compile(r"<a\s[^>]*?(?:id|name)=\"([^\"]+)\"", re.I)
FENCE = re.compile(r"^(```|~~~).*?^\1", re.M | re.S)
INLINE_CODE = re.compile(r"`[^`\n]*`")
# Repository pages on GitHub reached with "../../<route>" from the branch root
# (badges and links that must not name the repository owner).
GITHUB_ROUTES = {"actions", "issues", "pulls", "security", "releases", "discussions"}


SKIP_DIRS = {".git", ".venv", ".tools-venv", "__pycache__", ".pytest_cache", "node_modules"}


def tracked_files() -> set[str]:
    """Return the repository's tracked paths (POSIX, relative to the root).

    Outside a git checkout (a ZIP download or the anonymous export) every file below the root
    counts, apart from virtual environments and caches.
    """
    try:
        result = subprocess.run(["git", "ls-files", "-z"], cwd=REPO, capture_output=True, check=False)
    except FileNotFoundError:
        result = None
    if result is not None and result.returncode == 0 and result.stdout:
        return {name for name in result.stdout.decode("utf-8").split("\0") if name}
    files = set()
    for directory, directories, filenames in os.walk(REPO):
        directories[:] = [name for name in directories if name not in SKIP_DIRS]
        for name in filenames:
            files.add(Path(directory, name).relative_to(REPO).as_posix())
    return files


def is_frozen(path: str) -> bool:
    """Return True when ``path`` lies under a frozen prefix."""
    return any(path == prefix or path.startswith(prefix) for prefix in FROZEN_PREFIXES)


def github_slug(text: str) -> str:
    """Return the anchor GitHub generates for a heading text."""
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = text.replace("`", "").strip().lower()
    text = unicodedata.normalize("NFKC", text)
    text = "".join(ch for ch in text if ch.isalnum() or ch in " -_" or ord(ch) > 0x2FFF)
    return text.replace(" ", "-")


@cache
def anchors(path: Path) -> frozenset[str]:
    """Return every anchor defined in a Markdown file."""
    text = FENCE.sub("", path.read_text(encoding="utf-8", errors="replace"))
    found: set[str] = set(EXPLICIT_ANCHOR.findall(text))
    seen: dict[str, int] = {}
    for _, title in HEADING.findall(text):
        slug = github_slug(title)
        count = seen.get(slug, 0)
        found.add(slug if count == 0 else f"{slug}-{count}")
        seen[slug] = count + 1
    return frozenset(found)


def links_in(text: str) -> list[str]:
    """Return link targets outside code fences and inline code."""
    body = INLINE_CODE.sub("", FENCE.sub("", text))
    return LINK.findall(body) + REFERENCE.findall(body) + HTML_LINK.findall(body)


def check_file(name: str, tracked: set[str]) -> list[str]:
    """Return one problem string per broken link in ``name``."""
    source = REPO / name
    problems = []
    directories = {str(Path(p).parent.as_posix()) for p in tracked}
    for target in links_in(source.read_text(encoding="utf-8", errors="replace")):
        if re.match(r"^[a-z][a-z0-9+.-]*:", target, re.I):
            continue  # http, https, mailto and other schemes
        path_part, _, fragment = target.partition("#")
        path_part = unquote(path_part.split("?", 1)[0])
        if path_part.startswith("/"):
            problems.append(f"{name}: absolute link {target!r}; use a relative path")
            continue
        escaped = posixpath.normpath(posixpath.join(posixpath.dirname(name), path_part)).split("/")
        if escaped[:2] == ["..", ".."] and len(escaped) > 2 and escaped[2] in GITHUB_ROUTES:
            continue  # GitHub repository route, resolved by github.com
        resolved = (source.parent / path_part).resolve() if path_part else source
        try:
            relative = resolved.relative_to(REPO).as_posix()
        except ValueError:
            problems.append(f"{name}: link {target!r} leaves the repository")
            continue
        exists = relative in tracked or relative in directories or relative == "."
        if not exists:
            problems.append(f"{name}: missing target {target!r}")
            continue
        if fragment and resolved.suffix.lower() == ".md" and resolved.is_file():
            if unquote(fragment).lower() not in {a.lower() for a in anchors(resolved)}:
                problems.append(f"{name}: missing anchor {target!r}")
    return problems


def main(argv: list[str] | None = None) -> int:
    """Run the link check and return a process exit code."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("files", nargs="*", help="Markdown files to check (default: all tracked)")
    parser.add_argument("--include-frozen", action="store_true", help="also scan frozen records (report only)")
    parser.add_argument("--verbose", action="store_true", help="list every file checked")
    args = parser.parse_args(argv)

    tracked = tracked_files()
    names = args.files or sorted(p for p in tracked if p.lower().endswith(".md"))
    problems, checked, skipped = [], 0, 0
    for name in names:
        if name not in tracked:
            parser.error(f"{name} is not a tracked file. Run git add first or check the path.")
        if is_frozen(name) and not args.include_frozen and not args.files:
            skipped += 1
            continue
        checked += 1
        found = check_file(name, tracked)
        problems += found
        if args.verbose:
            print(f"{'FAIL' if found else 'ok  '} {name}")
    for problem in problems:
        print(problem)
    print(f"Checked {checked} Markdown files ({skipped} frozen files skipped): {len(problems)} broken link(s).")
    if problems:
        print("Fix each link above, or move the target back, then rerun this command.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
