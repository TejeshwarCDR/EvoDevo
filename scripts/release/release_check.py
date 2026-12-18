"""Run every release gate in order and print a PASS / FAIL / SKIP table.

Gates (in order):
  frozen     frozen code and records equal the registered amend3 branch,
             apart from R0's single dated pointer line in AMENDMENT_3_3.md;
             the release-replay digests are current
  identity   one author identity, no AI attribution in commits, tags or files
  ruff       lint and format check of the non-frozen Python (ruff.toml)
  codespell  spelling in documentation and non-frozen code
  links      Markdown links, anchors and the docs index
  tests      the full test suite (the same command as `make test`)
  results    the generated results equal docs/results (needs --data)
  export     the anonymous export builds and contains no private term
  secrets    detect-secrets over the tree and the release history
  cffconvert CITATION.cff is valid

Exits 1 if any gate fails. A gate that cannot run here (no analysis data, no
private release configuration) is SKIPPED with the reason.

Examples:
  python scripts/release/release_check.py --data .            (or: make release-check)
  python scripts/release/release_check.py --skip tests,results
  python scripts/release/release_check.py --only frozen
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts/release"))
sys.path.insert(0, str(REPO / "scripts/ci"))

BASE_REF = "origin/amend3"
GATES = ("frozen", "identity", "ruff", "codespell", "links", "tests", "results", "export", "secrets", "cffconvert")

# R-FROZEN: results-producing code, launch scripts and registration records.
FROZEN_PATHSPECS = (
    "evodevo/core",
    "evodevo/encoders",
    "evodevo/morphology",
    "evodevo/evaluation",
    "evodevo/evolution",
    "evodevo/campaign",
    "evodevo/experiments",
    "external",
    "results",
    "scripts/campaign",
    "scripts/win",
    "docs/decisions.md",
    "docs/final_decisions.md",
    "docs/analysis-protocol.md",
    ":(glob)**/PREREGISTRATION_EXT.md",
    ":(glob)docs/campaign_prep/**/AMENDMENT_*.md",
    ":(glob)**/*_DECISIONS.json",
    ":(glob)**/*_DECISIONS.md",
    ":(glob)**/a3_registration.json",
    ":(glob,icase)**/*ledger*",
    ":(glob)**/MAC_ORIGINAL_COPY_MANIFEST.json",
    ":(glob)**/ENV_MAC.md",
    ":(glob)**/ANALYSIS_NOTE_A3_3a.md",
    ":(glob)**/a3_analysis_note.json",
    "docs/campaign_prep/a3/A3_UNITS.json",
)
# R0 added one dated line to AMENDMENT_3_3.md and two new note files; their
# bytes are frozen at R0's commit (4753fa8).
POINTER_FILE = "docs/campaign_prep/a3/AMENDMENT_3_3.md"
POINTER_LINE = "2026-12-17: implementation note ANALYSIS_NOTE_A3_3a.md (no change to any registered element)."
R0_BLOBS = {
    "docs/campaign_prep/a3/ANALYSIS_NOTE_A3_3a.md": "7f44eae517e02867230c5d65a46fa796c24c9026",
    "docs/campaign_prep/a3/a3_analysis_note.json": "c635316dbbcfd50e294d1d505d5a544da6961b13",
}

# Attribution markers, assembled so this file does not match itself.
ATTRIBUTION = re.compile(
    "|".join(
        [
            r"co-" + r"authored-by\s*:",
            r"generated (with|by) \[?(claude|codex|copilot|chatgpt)",
            r"noreply@" + r"anthropic\.com",
            r"\b(claude|anthropic|openai|chatgpt|copilot|codex)\b",
        ]
    ),
    re.I,
)
FILE_ATTRIBUTION = re.compile(r"co-" + r"authored-by\s*:|noreply@" + r"anthropic\.com|generated with \[claude", re.I)
DATA_MANIFESTS = ("results/campaign/20260930T044002Z/manifest.json", "results/campaign/a2-production/manifest.json")
GENERIC_AFFILIATION = {"department", "school", "computing", "university", "institute", "college", "engineering"}


def git(*args: str, check: bool = True) -> str:
    """Run git in the repository and return its standard output."""
    return subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True, check=check).stdout


def tool(name: str) -> str | None:
    """Return the path of a pinned release tool (.tools-venv first, then PATH)."""
    folder = REPO / (".tools-venv/Scripts" if os.name == "nt" else ".tools-venv/bin")
    candidate = folder / (name + (".exe" if os.name == "nt" else ""))
    return str(candidate) if candidate.exists() else shutil.which(name)


def run(command: list[str], **kwargs) -> subprocess.CompletedProcess:
    """Run a command in the repository, capturing text output."""
    return subprocess.run(command, cwd=REPO, capture_output=True, text=True, **kwargs)


def missing_tool(name: str) -> tuple[str, str]:
    """Return the FAIL result for a release tool that is not installed."""
    return (
        "FAIL",
        f"{name} not found. Run `bash scripts/setup/bootstrap.sh --tools` (or install requirements-tools.txt).",
    )


def base_commit() -> str | None:
    """Return the merge base of HEAD and the registered branch, or None."""
    result = run(["git", "merge-base", "HEAD", BASE_REF])
    return result.stdout.strip() or None


# ----------------------------------------------------------------------------- gates
def gate_frozen(args) -> tuple[str, str]:
    """Frozen paths differ from the registered branch only by R0's pointer line and notes."""
    base = base_commit()
    if base is None:
        return "FAIL", f"{BASE_REF} not found. Run `git fetch origin amend3` (CI: checkout with fetch-depth 0)."
    changed = set(git("diff", "--name-only", base, "HEAD", "--", *FROZEN_PATHSPECS).split())
    dirty = set(git("status", "--porcelain", "--untracked-files=all", "--", *FROZEN_PATHSPECS).split("\n")) - {""}
    problems = [f"uncommitted change: {line[3:]}" for line in sorted(dirty)]
    for path in sorted(changed):
        if path == POINTER_FILE:
            diff = git("diff", "--unified=0", base, "HEAD", "--", path).splitlines()
            body = [line for line in diff if line[:1] in "+-" and not line.startswith(("+++", "---"))]
            if body != ["+" + POINTER_LINE]:
                problems.append(f"{path}: differs by more than R0's pointer line")
        elif path in R0_BLOBS:
            if git("rev-parse", f"HEAD:{path}").strip() != R0_BLOBS[path]:
                problems.append(f"{path}: differs from its R0 bytes")
        else:
            problems.append(f"changed: {path}")
    for path in R0_BLOBS:
        if run(["git", "cat-file", "-e", f"HEAD:{path}"]).returncode != 0:
            problems.append(f"{path}: missing")
    replay = run([sys.executable, "scripts/release/refresh_replay.py", "--check"])
    if replay.returncode:
        problems.append("release-replay digests are stale (run scripts/release/refresh_replay.py)")
    if problems:
        return "FAIL", "; ".join(problems[:8]) + (f" (+{len(problems) - 8} more)" if len(problems) > 8 else "")
    return "PASS", f"only R0's pointer line and notes differ from {BASE_REF} at {base[:7]}; replay digests current"


def expected_identity(args) -> tuple[str, str] | None:
    """Return the expected (name, email) from --identity, the environment or local git config."""
    text = args.identity or os.environ.get("EVODEVO_RELEASE_IDENTITY", "")
    match = re.fullmatch(r"\s*(.+?)\s*<([^>]+)>\s*", text)
    if match:
        return match.group(1), match.group(2)
    name = git("config", "--local", "user.name", check=False).strip()
    email = git("config", "--local", "user.email", check=False).strip()
    return (name, email) if name and email else None


def gate_identity(args) -> tuple[str, str]:
    """One identity authored and committed every release commit; no attribution anywhere."""
    base = base_commit()
    if base is None:
        return "FAIL", f"{BASE_REF} not found. Run `git fetch origin amend3`."
    log = git("log", "--format=%H%x00%an%x00%ae%x00%cn%x00%ce%x00%B%x1e", f"{base}..HEAD")
    commits = [entry.strip("\n").split("\x00") for entry in log.split("\x1e") if entry.strip()]
    problems, identities = [], set()
    for sha, an, ae, cn, ce, body in commits:
        identities.update({(an, ae), (cn, ce)})
        if ATTRIBUTION.search(body):
            problems.append(f"attribution text in commit {sha[:7]}")
    expected = expected_identity(args)
    if expected and identities - {expected}:
        problems.append(f"{len(identities - {expected})} commit identit(y/ies) differ from the expected one")
    if not expected and len(identities) > 1:
        problems.append(f"{len(identities)} different author/committer identities")
    tags = git("for-each-ref", "--format=%(refname:short)", "refs/tags").split()
    for tag in tags:
        target = git("rev-list", "-n", "1", tag, check=False).strip()
        in_range = target and run(["git", "merge-base", "--is-ancestor", base, target]).returncode == 0
        if in_range and target != base and ATTRIBUTION.search(git("cat-file", "-p", tag, check=False)):
            problems.append(f"attribution text in tag {tag}")
    from check_links import is_frozen  # noqa: PLC0415

    this_file = Path(__file__).resolve().relative_to(REPO).as_posix()
    for path in git("ls-files").splitlines():
        # Frozen records are inherited from amend3 (one describes an attribution check); never scanned here.
        if path == this_file or is_frozen(path):
            continue
        try:
            if FILE_ATTRIBUTION.search((REPO / path).read_text(encoding="utf-8", errors="ignore")):
                problems.append(f"attribution text in {path}")
        except (IsADirectoryError, FileNotFoundError):
            continue
    settings = REPO / ".claude/settings.local.json"
    if settings.is_file():
        exclude = (REPO / ".git/info/exclude").read_text(encoding="utf-8", errors="ignore")
        if '"commit": ""' not in settings.read_text(encoding="utf-8").replace('":"', '": "'):
            problems.append(".claude/settings.local.json does not clear commit attribution")
        if ".claude/" not in exclude.split():
            problems.append(".claude/ is not in .git/info/exclude")
    if problems:
        return "FAIL", "; ".join(problems[:6])
    source = "matches the expected identity" if expected else "single identity (no expected identity configured)"
    return "PASS", f"{len(commits)} commits since {base[:7]}, {source}; no attribution in commits, tags or files"


def gate_ruff(args) -> tuple[str, str]:
    """ruff check and ruff format --check pass on the included paths."""
    ruff = tool("ruff")
    if not ruff:
        return missing_tool("ruff")
    check, fmt = run([ruff, "check", "--quiet"]), run([ruff, "format", "--check", "--quiet"])
    if check.returncode or fmt.returncode:
        detail = (check.stdout + fmt.stdout).strip().splitlines()[:5]
        return "FAIL", "; ".join(detail) + " (fix with `make format`)"
    version = run([ruff, "--version"]).stdout.strip()
    return "PASS", f"{version}: 0 lint errors, formatting clean"


def spelling_targets() -> list[str]:
    """Return the documentation and non-frozen code that codespell checks."""
    from check_links import is_frozen  # noqa: PLC0415

    records = {"ENVIRONMENT_REPORT.md"}
    docs = [
        p
        for p in git("ls-files", "*.md", "*.cff").splitlines()
        if not is_frozen(p) and p not in records and not p.startswith("docs/campaign_prep/")
    ]
    code = [
        "evodevo/analysis/final",
        "scripts/release",
        "scripts/ci",
        "scripts/setup",
        "tests/analysis_final",
        ".github",
    ]
    return docs + [p for p in code if (REPO / p).exists()]


def gate_codespell(args) -> tuple[str, str]:
    """codespell finds no typo outside the domain-word ignore list."""
    codespell = tool("codespell")
    if not codespell:
        return missing_tool("codespell")
    targets = spelling_targets()
    result = run([codespell, "-I", "scripts/ci/codespell-ignore-words.txt", *targets])
    if result.returncode:
        lines = result.stdout.strip().splitlines()
        return "FAIL", f"{len(lines)} typo(s): " + "; ".join(lines[:4])
    return "PASS", f"codespell {run([codespell, '--version']).stdout.strip()}: {len(targets)} paths, 0 typos"


def gate_links(args) -> tuple[str, str]:
    """Local links and anchors resolve, and docs/README.md lists every document once."""
    links = run([sys.executable, "scripts/ci/check_links.py"])
    index = run([sys.executable, "scripts/ci/check_docs_index.py"])
    summary = f"{links.stdout.strip().splitlines()[-1] if links.stdout else ''} {index.stdout.strip().splitlines()[-1]}"
    if links.returncode or index.returncode:
        return "FAIL", (links.stdout + index.stdout).strip().splitlines()[0] + " ... " + summary
    return "PASS", summary


def gate_tests(args) -> tuple[str, str]:
    """The full test suite passes (skips are listed by reason)."""
    command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-rs"]
    result = run(command)
    lines = result.stdout.strip().splitlines()
    summary = next((line for line in reversed(lines) if re.search(r"\d+ (passed|failed|error)", line)), "")
    if result.returncode:
        failed = [line for line in lines if line.startswith(("FAILED", "ERROR"))]
        return "FAIL", f"{summary.strip('= ')}; first: {failed[:3]}"
    return "PASS", summary.strip("= ")


def gate_results(args) -> tuple[str, str]:
    """The generated results equal docs/results, byte for byte."""
    roots = [Path(d).expanduser() for d in args.data]
    if not any(all((root / m).is_file() for m in DATA_MANIFESTS) for root in roots):
        return "SKIP", "no analysis data under --data (CI). Download it (DATA.md) and pass --data <root>."
    command = [sys.executable, "-m", "evodevo.analysis.final", "check", "--data", *map(str, roots)]
    result = run([*command, "--against", "docs/results"])
    last = result.stdout.strip().splitlines()[-1] if result.stdout.strip() else result.stderr.strip()[-200:]
    return ("PASS" if result.returncode == 0 else "FAIL"), last


def identity_terms(config: Path) -> list[bytes]:
    """Return extra private terms: CITATION.cff names and affiliation words, local git identity."""
    import yaml  # noqa: PLC0415

    terms: set[str] = set()
    citation = yaml.safe_load((REPO / "CITATION.cff").read_text(encoding="utf-8"))
    for author in citation.get("authors", []):
        for key in ("given-names", "family-names"):
            terms.update(w for w in re.split(r"[\s.]+", str(author.get(key, ""))) if len(w) >= 5)
        for word in re.findall(r"[A-Za-z]+", str(author.get("affiliation", ""))):
            if len(word) >= 5 and word[0].isupper() and word.lower() not in GENERIC_AFFILIATION:
                terms.add(word)
    for key in ("user.name", "user.email"):
        value = git("config", "--local", key, check=False).strip()
        if value:
            terms.add(value)
    return [t.encode() for t in sorted(terms)]


def gate_export(args) -> tuple[str, str]:
    """The anonymous export of HEAD builds, passes its own scan and contains no private term."""
    config = Path(args.release_config)
    if not config.is_file():
        return "SKIP", f"no private release configuration ({config.name}); copy release.local.yaml.example"
    from _privacy import IDENTITY_FIELDS, SECRET_FIELDS, private_pattern  # noqa: PLC0415

    with tempfile.TemporaryDirectory(prefix="evodevo-export-") as out:
        result = run(
            [sys.executable, "scripts/release/make_anonymous_export.py", "HEAD", "--config", str(config), "--out", out]
        )
        if result.returncode:
            return "FAIL", (result.stderr or result.stdout).strip().splitlines()[-1]
        archive = Path(out) / "evodevo-anon-HEAD.zip"
        configured = private_pattern(config, IDENTITY_FIELDS + SECRET_FIELDS)
        extra = identity_terms(config)
        pattern = re.compile(b"|".join(re.escape(t) for t in extra), re.I) if extra else None
        hits = files = 0
        with zipfile.ZipFile(archive) as bundle:
            for member in bundle.infolist():
                files += 1
                body = member.filename.encode() + b"\n" + bundle.read(member)
                hits += sum(len(p.findall(body)) for p in (configured, pattern) if p is not None)
        size = archive.stat().st_size
    if hits:
        return "FAIL", f"{hits} private-term hit(s) in the export; inspect it locally (terms are not printed)"
    return (
        "PASS",
        f"{files} files, {size / 1e6:.1f} MB; own scan 0 hits; independent scan 0 hits ({len(extra)} extra terms)",
    )


def gate_secrets(args) -> tuple[str, str]:
    """detect-secrets finds nothing in the tree or the release history; no local config is tracked."""
    detector = tool("detect-secrets")
    if not detector:
        return missing_tool("detect-secrets")
    tracked = git("ls-files").splitlines()
    leaked = [p for p in tracked if re.search(r"(^|/)(campaign|release)\.local[^/]*\.ya?ml$", p)]
    # SHA-256 digests and provenance IDs fill the records; entropy plugins flag
    # every one of them. All other detectors (keys, tokens, passwords) run.
    disable = ["--disable-plugin", "HexHighEntropyString", "--disable-plugin", "Base64HighEntropyString"]
    import json  # noqa: PLC0415

    findings: dict[str, list] = {}
    for start in range(0, len(tracked), 400):
        chunk = tracked[start : start + 400]
        scan = run([detector, "scan", *disable, *chunk])
        findings.update(json.loads(scan.stdout or "{}").get("results", {}))
    base = base_commit()
    history = 0
    if base:
        with tempfile.TemporaryDirectory(prefix="evodevo-history-") as temp:
            patch = Path(temp) / "release-history.patch"
            patch.write_text(git("log", "-p", "--format=commit %H%n%B", f"{base}..HEAD"), encoding="utf-8")
            scan = subprocess.run([detector, "scan", *disable, str(patch)], cwd=temp, capture_output=True, text=True)
            history = sum(len(v) for v in json.loads(scan.stdout or "{}").get("results", {}).values())
            config = Path(args.release_config)
            if config.is_file():
                from _privacy import SECRET_FIELDS, private_pattern  # noqa: PLC0415

                pattern = private_pattern(config, SECRET_FIELDS) if _has_terms(config) else None
                if pattern is not None:
                    history += len(pattern.findall(patch.read_bytes()))
    fixtures = sorted(p for p in findings if p.startswith("tests/"))
    real = sorted(p for p in findings if not p.startswith("tests/"))
    if real or history or leaked:
        detail = [f"{len(real)} file(s): {real[:3]}" if real else "", f"{history} in history" if history else ""]
        detail.append(f"tracked local config: {leaked}" if leaked else "")
        return "FAIL", "; ".join(d for d in detail if d)
    note = f"; test fixtures allowed: {fixtures}" if fixtures else ""
    return "PASS", f"{len(tracked)} tracked files and {base[:7] if base else '?'}..HEAD history: 0 findings{note}"


def _has_terms(config: Path) -> bool:
    """Return True when the private configuration lists any topic or token."""
    import yaml  # noqa: PLC0415

    values = yaml.safe_load(config.read_text(encoding="utf-8")) or {}
    return any(values.get(field) for field in ("topics", "tokens"))


def gate_cffconvert(args) -> tuple[str, str]:
    """CITATION.cff validates against the CFF 1.2.0 schema."""
    cffconvert = tool("cffconvert")
    if not cffconvert:
        return missing_tool("cffconvert")
    result = run([cffconvert, "--validate", "-i", "CITATION.cff"])
    text = (result.stdout + result.stderr).strip().splitlines()
    return ("PASS" if result.returncode == 0 else "FAIL"), (text[-1] if text else "")


# ------------------------------------------------------------------------------ main
def parse_gate_list(text: str | None, parser) -> set[str]:
    """Parse a comma-separated gate list, rejecting unknown names."""
    names = {name.strip() for name in (text or "").split(",") if name.strip()}
    unknown = names - set(GATES)
    if unknown:
        parser.error(f"unknown gate(s) {sorted(unknown)}; choose from {', '.join(GATES)}")
    return names


def main(argv: list[str] | None = None) -> int:
    """Run the selected gates and return 1 if any failed."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data", nargs="+", default=["."], help="analysis data root(s) for the results gate")
    parser.add_argument("--only", help="comma-separated gates to run")
    parser.add_argument("--skip", help="comma-separated gates to skip")
    parser.add_argument("--release-config", default=str(REPO / "release.local.yaml"), help="private term list")
    parser.add_argument("--identity", help='expected "Name <email>" (default: local git config)')
    args = parser.parse_args(argv)
    only, skip = parse_gate_list(args.only, parser), parse_gate_list(args.skip, parser)

    rows = []
    for name in GATES:
        if (only and name not in only) or name in skip:
            continue
        print(f">> {name} ...", flush=True)
        started = time.monotonic()
        try:
            status, detail = globals()[f"gate_{name}"](args)
        except Exception as error:  # a crashing gate is a FAIL with its reason, never a silent pass
            status, detail = "FAIL", f"{type(error).__name__}: {error}"
        rows.append((name, status, time.monotonic() - started, detail))
        print(f"   {status}: {detail}", flush=True)

    width = max((len(r[0]) for r in rows), default=4)
    print(f"\n{'gate':<{width}}  status  seconds  detail")
    for name, status, seconds, detail in rows:
        print(f"{name:<{width}}  {status:<6}  {seconds:7.1f}  {detail}")
    failed = [r[0] for r in rows if r[1] == "FAIL"]
    print(f"\nRELEASE CHECK: {'FAIL (' + ', '.join(failed) + ')' if failed else 'PASS'}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
