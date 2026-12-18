"""Check that docs/README.md links every tracked Markdown document exactly once.

Scope: every tracked ``*.md`` file at the top level and under ``docs/``.
Missing documents and duplicate entries are reported with the fix to make.

Example:
    python scripts/ci/check_docs_index.py
"""

from __future__ import annotations

import argparse
import collections
import posixpath
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from check_links import REPO, links_in, tracked_files  # noqa: E402

INDEX = "docs/README.md"


def in_scope(path: str) -> bool:
    """Return True for top-level and docs/ Markdown files other than the index."""
    return path.endswith(".md") and path != INDEX and ("/" not in path or path.startswith("docs/"))


def indexed_targets() -> collections.Counter:
    """Count the repository paths that the index links to."""
    text = (REPO / INDEX).read_text(encoding="utf-8")
    counts: collections.Counter = collections.Counter()
    for target in links_in(text):
        if "://" in target or target.startswith("mailto:"):
            continue
        path = target.split("#", 1)[0]
        if path:
            counts[posixpath.normpath(posixpath.join("docs", path))] += 1
    return counts


def main(argv: list[str] | None = None) -> int:
    """Run the index check and return a process exit code."""
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.parse_args(argv)
    documents = sorted(p for p in tracked_files() if in_scope(p))
    counts = indexed_targets()
    missing = [p for p in documents if counts[p] == 0]
    duplicated = [p for p in documents if counts[p] > 1]
    for path in missing:
        print(f"not listed in {INDEX}: {path} (add it under the matching heading)")
    for path in duplicated:
        print(f"listed {counts[path]} times in {INDEX}: {path} (keep one entry)")
    print(f"{len(documents)} documents; {len(missing)} missing, {len(duplicated)} duplicated.")
    return 1 if missing or duplicated else 0


if __name__ == "__main__":
    sys.exit(main())
