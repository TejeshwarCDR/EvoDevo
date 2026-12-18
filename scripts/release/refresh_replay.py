"""Refresh or check the release-replay digests of the final-analysis sources.

The Amendment 3 decision records hash every ``evodevo/**/*.py`` file. On the
``release`` branch the reviewed additions under ``evodevo/analysis/final/``
are accepted through ``evodevo/extension/a3_release_replay.json``, which pins
one SHA-256 per file. After any edit to those sources, run this script so the
record verification (``a3_alloc.verify_record`` and ``a3_alloc.check``) keeps
passing. It only ever rewrites the ``additions`` block, and only for paths
under ``evodevo/analysis/final/``; the frozen record digests and the
replacement entries are never changed.

Examples:
    python scripts/release/refresh_replay.py --check   # exit 1 if stale
    python scripts/release/refresh_replay.py           # rewrite digests
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
POLICY = REPO / "evodevo/extension/a3_release_replay.json"
PREFIX = "evodevo/analysis/final/"


def current_digests() -> dict[str, str]:
    """Return the digest of every final-analysis source, as a3_alloc hashes it."""
    sys.path.insert(0, str(REPO))
    from evodevo.extension.a3_io import sha256  # noqa: PLC0415 - import after sys.path

    return {
        path.relative_to(REPO).as_posix(): sha256(path)
        for path in sorted((REPO / PREFIX).rglob("*.py"))
        if "__pycache__" not in path.parts
    }


def main(argv: list[str] | None = None) -> int:
    """Compare or rewrite the additions block and return an exit code."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="report stale digests and exit 1 instead of writing")
    args = parser.parse_args(argv)

    policy = json.loads(POLICY.read_text(encoding="utf-8"))
    recorded = policy["additions"]
    outside = sorted(p for p in recorded if not p.startswith(PREFIX))
    if outside:
        print(f"Unexpected additions outside {PREFIX}: {outside}. Review {POLICY.name} by hand.")
        return 2
    fresh = current_digests()
    stale = sorted(p for p in fresh.keys() | recorded.keys() if fresh.get(p) != recorded.get(p))
    if not stale:
        print(f"Release replay digests are current ({len(fresh)} files).")
        return 0
    for path in stale:
        print(f"{'stale' if path in fresh and path in recorded else 'added' if path in fresh else 'removed'}: {path}")
    if args.check:
        print("Run `python scripts/release/refresh_replay.py` to refresh the digests, then rerun the tests.")
        return 1
    policy["additions"] = dict(sorted(fresh.items()))
    POLICY.write_text(json.dumps(policy, indent=2) + "\n", encoding="utf-8")
    print(f"Updated {len(stale)} digest(s) in {POLICY.relative_to(REPO)}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
