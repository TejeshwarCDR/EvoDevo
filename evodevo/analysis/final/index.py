"""Results status board and the main README's generated section."""

from __future__ import annotations

import json
from statistics import median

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
    """Return the Markdown status table of experiments E1 to E5."""
    experiments = summary["experiments"]
    ids = ("E1", "E2", "E2_post_run", "E3", "E3_post_run", "E4", "E5")
    return md_table(
        ["Experiment", "Status"],
        [[key.replace("_", " "), experiments.get(key, {}).get("status", "PENDING")] for key in ids],
    )


def write_index(out, summary):
    """Write ``README.md`` (status board and report links) into the results directory."""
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


def readme_results(summary):
    """Return the generated Markdown block placed between the README results markers."""
    lines = [status_board(summary)]
    arms = ("direct", "nca", "rule_based")
    tasks = summary.get("experiments", {}).get("E1", {}).get("tasks", {})
    order = ("Walker-v0", "UpStepper-v0", "ObstacleTraverser-v1")
    rows = []
    for task in order:
        if task not in tasks:
            continue
        cells = []
        for arm in arms:
            runs = tasks[task][arm].values()
            value = median(run["metrics"]["best_at_300"] for run in runs)
            cells.append(f"{value:.3f} [P:E1/{task}/primary/{arm}/median]")
        rows.append([task, *cells])
    if rows:
        lines.extend(
            [
                "### E1 primary endpoint — median best fitness at 300 genome evaluations",
                md_table(["Task", *arms], rows),
            ]
        )
    verdicts = summary.get("verdicts", {})
    scope = {
        "Floor check": "E1 ObstacleTraverser-v1 primary endpoint vs valid generation zero: ",
        "P1": "E1 Walker-v0 primary endpoint: ",
        "P2": "Descriptive comparison of task-specific E1 primary estimates: ",
        "P4": "Descriptive comparison of task-specific E1 primary estimates: ",
    }
    if verdicts:
        lines.extend(
            [
                "### Registered hypotheses and verdicts",
                md_table(
                    ["Hypothesis", "Status", "Verdict"],
                    [
                        [
                            name,
                            record["status"],
                            scope.get(name, "")
                            + record["verdict"].replace(
                                "(see reliability.md)", "(see [champion reliability](docs/results/reliability.md))"
                            ),
                        ]
                        for name, record in verdicts.items()
                    ],
                ),
            ]
        )
    lines.append("[Results and provenance](docs/results/README.md)")
    return "\n\n".join(lines)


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
    lines = readme_results(summary)
    newline = "\r\n" if before[left:].startswith(b"\r\n") else "\n"
    updated = before[:left] + (newline * 2 + lines.replace("\n", newline) + newline * 2).encode() + before[right:]
    if updated != before:
        readme_path.write_bytes(updated)
