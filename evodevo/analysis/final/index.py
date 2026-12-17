"""Results status board and the main README's generated section."""
from __future__ import annotations

import json

from .common import md_table, write_text

BEGIN = "<!-- results:begin -->"
END = "<!-- results:end -->"

REPORTS = {
    "e1_main.md": "E1 primary endpoint and data integrity",
    "reliability.md": "Champion re-evaluation and descriptive robustness",
    "dynamics.md": "Search dynamics",
    "morphology.md": "Champion morphology",
    "e5_encoding.md": "E5 encoding study",
    "mutation_step.md": "Mutation step size and calibration",
    "hypotheses.md": "Registered hypotheses and verdicts",
    "pending.md": "Campaign status and arrival checks",
    "paper_facts.md": "Paper facts and provenance",
}


def status_board(summary):
    experiments = summary["experiments"]
    ids = ("E1", "E2", "E2_post_run", "E3", "E3_post_run", "E5")
    return md_table(["Experiment", "Status"], [
        [key.replace("_", " "), experiments.get(key, {}).get("status", "PENDING")] for key in ids
    ])


def write_index(out, summary):
    links = [f"- [{title}]({name})" for name, title in REPORTS.items()]
    lines = [
        "# Research results",
        "",
        status_board(summary),
        "",
        *links,
        "",
        "The [results summary](results_summary.json), [provenance](provenance.json) and "
        "[data sources](data_sources.json) accompany the [tables](tables/) and [figures](figures/).",
        "",
        "From the repository root, regenerate with `make results` and verify with `make results-check`. "
        "Add transferred campaign roots with `DATA='. campaign_data'`.",
        "",
    ]
    write_text(out / "README.md", "\n".join(lines))


def refresh_readme(summary_path, readme_path):
    """Replace only the byte range between the single pair of README markers."""
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    before = readme_path.read_bytes()
    start, end = BEGIN.encode(), END.encode()
    if before.count(start) != 1 or before.count(end) != 1:
        raise ValueError("README must contain exactly one pair of results markers")
    left, right = before.index(start) + len(start), before.index(end)
    if left > right:
        raise ValueError("README results markers are out of order")
    lines = status_board(summary) + "\n\n[Results and provenance](docs/results/README.md)"
    newline = "\r\n" if before[left:].startswith(b"\r\n") else "\n"
    updated = before[:left] + (newline * 2 + lines.replace("\n", newline) + newline * 2).encode() + before[right:]
    if updated != before:
        readme_path.write_bytes(updated)
