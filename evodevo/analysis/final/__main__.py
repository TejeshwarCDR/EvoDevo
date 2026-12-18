"""Command-line entry point for the final analysis."""

from __future__ import annotations

import argparse
import filecmp
import os
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

MAX_BYTES = 15_000_000

EXAMPLES = """examples:
  python -m evodevo.analysis.final run --data ./campaign_data --out /tmp/evodevo-results
  python -m evodevo.analysis.final check --data . --against docs/results
  python -m evodevo.analysis.final readme --summary docs/results/results_summary.json --readme README.md
"""


def artifacts(directory):
    """Map relative artifact paths to files, ignoring macOS Finder metadata."""
    return {
        path.relative_to(directory): path
        for path in directory.rglob("*")
        if path.is_file() and path.name != ".DS_Store"
    }


def differences(generated, reference):
    """Yield one line per artifact that is missing, extra or different between two output trees."""
    actual, expected = artifacts(generated), artifacts(reference)
    for name in sorted(actual.keys() | expected.keys()):
        if name not in expected:
            yield f"missing from reference: {name}"
        elif name not in actual:
            yield f"extra in reference: {name}"
        elif not filecmp.cmp(actual[name], expected[name], shallow=False):
            yield f"differs: {name}"


def publish(generated, destination):
    """Finish analysis before replacing any prior generated artifacts."""
    files = artifacts(generated)
    if artifacts(destination).keys() - files.keys():
        raise ValueError("The destination contains files outside this run. Choose a fresh output directory.")
    for relative, source in files.items():
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.parent.resolve().is_relative_to(destination):
            raise ValueError("Output artifact would write outside its destination")
        if target.is_symlink():
            raise ValueError("Output artifact would replace a symbolic link")
        with TemporaryDirectory(dir=target.parent) as stage:
            candidate = Path(stage) / target.name
            shutil.copyfile(source, candidate)
            os.replace(candidate, target)


def main(argv=None):
    """Run the ``run``, ``check`` or ``readme`` subcommand and return an exit code."""
    parser = argparse.ArgumentParser(
        prog="python -m evodevo.analysis.final",
        description="Regenerate, verify or summarize the release analysis (docs/results/).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=EXAMPLES,
    )
    commands = parser.add_subparsers(dest="command", required=True)
    for name, flag, text in (
        ("run", "--out", "write the reports, tables and figures into a new output directory"),
        ("check", "--against", "regenerate in a temporary directory and compare byte for byte"),
    ):
        command = commands.add_parser(
            name,
            help=text,
            description=text.capitalize() + ".",
            epilog=EXAMPLES,
            formatter_class=argparse.RawDescriptionHelpFormatter,
        )
        command.add_argument(
            "--data",
            required=True,
            nargs="+",
            type=Path,
            help="one or more data roots, each holding results/campaign/<id>/ (see DATA.md)",
        )
        command.add_argument(
            flag,
            required=True,
            type=Path,
            dest="destination",
            help="output directory" if name == "run" else "directory of committed results",
        )
    readme = commands.add_parser(
        "readme",
        help="refresh the README block between the results markers",
        epilog=EXAMPLES,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    readme.add_argument("--summary", required=True, type=Path, help="results_summary.json to read")
    readme.add_argument("--readme", required=True, type=Path, help="README file to update in place")
    args = parser.parse_args(argv)
    if args.command == "readme":
        from .index import refresh_readme

        refresh_readme(args.summary, args.readme)
        return 0

    from .run_all import REPO, generate

    data = [path.expanduser().resolve() for path in args.data]
    if any(not path.is_dir() for path in data):
        parser.error("Every --data root must be an existing directory. Extract the data package first (DATA.md).")
    destination = args.destination.expanduser().resolve()
    if args.command == "run" and (
        destination in data or any(destination.is_relative_to(root / "results") for root in {*data, REPO})
    ):
        parser.error("Choose an output directory separate from the input data")
    with TemporaryDirectory(prefix="evodevo-final-") as stage:
        generated = Path(stage)
        summary = generate(data, generated)
        size = sum(path.stat().st_size for path in artifacts(generated).values())
        if size > MAX_BYTES:
            for path in (generated / "figures").glob("*.png"):
                if path.name not in (generated / "README.md").read_text():
                    path.unlink()
            size = sum(path.stat().st_size for path in artifacts(generated).values())
        if size > MAX_BYTES:
            parser.error("Generated results exceed 15 MB")
        if args.command == "check":
            mismatches = list(differences(generated, destination))
            if mismatches:
                print("\n".join(mismatches))
                print(
                    "Generated results differ. Regenerate with `make results`, or check that --data "
                    "points at the complete data package."
                )
                return 1
            print(f"Results match ({len(artifacts(generated))} files).")
            return 0
        publish(generated, destination)
        status = summary["experiments"]
        print(
            f"E1 {status['E1']['status']}, E5 {status.get('E5', {}).get('status', 'PENDING')}. "
            f"Wrote {len(artifacts(generated))} files ({size:,} bytes)."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
