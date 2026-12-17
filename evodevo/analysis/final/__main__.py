"""Command-line entry point for the final analysis."""
from __future__ import annotations

import argparse
import filecmp
import os
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

MAX_BYTES = 15_000_000


def artifacts(directory):
    """Map relative artifact paths to files, ignoring macOS Finder metadata."""
    return {path.relative_to(directory): path for path in directory.rglob("*")
            if path.is_file() and path.name != ".DS_Store"}


def differences(generated, reference):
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
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name, flag in (("run", "--out"), ("check", "--against")):
        command = commands.add_parser(name)
        command.add_argument("--data", required=True, nargs="+", type=Path)
        command.add_argument(flag, required=True, type=Path, dest="destination")
    readme = commands.add_parser("readme")
    readme.add_argument("--summary", required=True, type=Path)
    readme.add_argument("--readme", required=True, type=Path)
    args = parser.parse_args(argv)
    if args.command == "readme":
        from .index import refresh_readme

        refresh_readme(args.summary, args.readme)
        return 0

    from .run_all import REPO, generate

    data = [path.expanduser().resolve() for path in args.data]
    if any(not path.is_dir() for path in data):
        parser.error("Every data root must be a directory")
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
                return 1
            print(f"Results match ({len(artifacts(generated))} files).")
            return 0
        publish(generated, destination)
        status = summary["experiments"]
        print(f"E1 {status['E1']['status']}, E5 {status.get('E5', {}).get('status', 'PENDING')}. "
              f"Wrote {len(artifacts(generated))} files ({size:,} bytes).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
