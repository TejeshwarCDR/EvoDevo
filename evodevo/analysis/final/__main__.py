"""Command-line entry point for the final analysis."""

from __future__ import annotations

import argparse
import filecmp
import json
import os
import re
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


ROOT_LABEL = re.compile(r"\b(?:repo|campaign_data(?:_\d+)?):(?=results/)")


def _without_root_labels(value):
    """Replace data-root labels of ``results/`` inputs with one placeholder, recursively."""
    if isinstance(value, str):
        return ROOT_LABEL.sub("<data>:", value)
    if isinstance(value, list):
        return [_without_root_labels(item) for item in value]
    if isinstance(value, dict):
        relabelled = {_without_root_labels(key): _without_root_labels(item) for key, item in value.items()}
        relabelled.pop("roots", None)  # the description of the data roots themselves
        if isinstance(relabelled.get("files"), list):
            relabelled["files"] = sorted(relabelled["files"])  # sorted by label, so the order follows the label
        return relabelled
    return value


def same_apart_from_root_labels(left, right):
    """True when two text artifacts differ only in where the data root was (``repo:`` vs ``campaign_data:``).

    The label records whether the campaign data sat inside the repository or in a separate folder
    (DATA.md). Every number, input path and input SHA-256 must still be identical.
    """
    if left.suffix not in {".json", ".md", ".csv"}:
        return False
    try:
        a, b = left.read_text(encoding="utf-8"), right.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return False
    if left.suffix == ".json":
        canonical = [json.dumps(_without_root_labels(json.loads(text)), sort_keys=True) for text in (a, b)]
        return canonical[0] == canonical[1]
    return ROOT_LABEL.sub("<data>:", a) == ROOT_LABEL.sub("<data>:", b)


def differences(generated, reference, relabelled=None):
    """Yield one line per artifact that is missing, extra or different between two output trees.

    Artifacts that differ only in data-root labels are not differences; their names are appended to
    ``relabelled`` when a list is given.
    """
    actual, expected = artifacts(generated), artifacts(reference)
    for name in sorted(actual.keys() | expected.keys()):
        if name not in expected:
            yield f"missing from reference: {name}"
        elif name not in actual:
            yield f"extra in reference: {name}"
        elif not filecmp.cmp(actual[name], expected[name], shallow=False):
            if same_apart_from_root_labels(actual[name], expected[name]):
                if relabelled is not None:
                    relabelled.append(str(name))
            else:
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
        try:
            summary = generate(data, generated)
        except ValueError as error:
            parser.exit(
                2,
                f"{parser.prog}: {error}.\nPoint --data at the extracted data package (DATA.md); it must "
                "contain results/campaign/20260930T044002Z and results/campaign/a2-production.\n",
            )
        size = sum(path.stat().st_size for path in artifacts(generated).values())
        if size > MAX_BYTES:
            for path in (generated / "figures").glob("*.png"):
                if path.name not in (generated / "README.md").read_text():
                    path.unlink()
            size = sum(path.stat().st_size for path in artifacts(generated).values())
        if size > MAX_BYTES:
            parser.error("Generated results exceed 15 MB")
        if args.command == "check":
            relabelled = []
            mismatches = list(differences(generated, destination, relabelled))
            if mismatches:
                print("\n".join(mismatches))
                print(
                    "Generated results differ. Regenerate with `make results`, or check that --data "
                    "points at the complete data package."
                )
                return 1
            if relabelled:
                print(
                    f"{len(relabelled)} files differ only in data-root labels (campaign_data: instead of "
                    f"repo:, because --data is outside the repository): {', '.join(relabelled)}."
                )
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
