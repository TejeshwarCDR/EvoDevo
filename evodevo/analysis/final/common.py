"""Shared infrastructure: data roots, file hashing, provenance registry, deterministic writers.

Every number that reaches a report, table or JSON goes through ``Prov.put``; its ID resolves in
provenance.json to the input files (path relative to a named data root + sha256), the
record/field it came from, and the script + function that computed it.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import os
from pathlib import Path

SCRIPT_ROOT = Path(__file__).resolve().parents[1]


# --------------------------------------------------------------------------- roots and paths
class Roots:
    """Named data roots. A file is always recorded as ``<root label>:<relative path>``."""

    def __init__(self, data_roots, repo):
        self.repo = Path(repo).resolve()
        self.data = [Path(r).resolve() for r in data_roots]
        external = tuple(dict.fromkeys(root for root in self.data if root != self.repo))
        self.labels = {self.repo: "repo"}
        self.labels.update(
            {root: "campaign_data" if i == 0 else f"campaign_data_{i + 1}" for i, root in enumerate(external)}
        )

    def label(self, path):
        """Return ``root-label:relative/path`` for a path inside a declared data root."""
        path = Path(path).resolve()
        best = None
        for root, label in self.labels.items():
            try:
                rel = path.relative_to(root)
            except ValueError:
                continue
            if best is None or len(root.parts) > len(best[0].parts):
                best = (root, label, rel)
        if best is None:
            raise ValueError("Provenance input is outside the declared data roots")
        return f"{best[1]}:{best[2].as_posix()}"

    def describe(self):
        """Map each data-root label to a short human description."""
        return {
            label: "repository checkout" if label == "repo" else "additional data root"
            for label in sorted(self.labels.values())
        }


# --------------------------------------------------------------------------- hashing
def sha256_file(path):
    """Return the SHA-256 hex digest of a file's raw bytes."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


# --------------------------------------------------------------------------- numbers
def clean(value):
    """JSON-safe, deterministic representation (NaN/inf -> None with a tag kept by callers)."""
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return None
        return value
    if hasattr(value, "item") and not isinstance(value, (list, dict, str)):
        return clean(value.item())
    if isinstance(value, dict):
        return {str(k): clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean(v) for v in value]
    return value


def fmt(value, digits=4):
    """Fixed formatting for reports: never silently rounds the stored value (the full-precision
    value lives in provenance.json); the report shows ``digits`` significant digits."""
    if value is None:
        return "NOT AVAILABLE"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, int):
        return f"{value:,}" if abs(value) >= 10000 else str(value)
    if isinstance(value, float):
        if math.isnan(value):
            return "NaN"
        if value == 0:
            return "0"
        if abs(value) >= 1e5 or abs(value) < 1e-3:
            return f"{value:.{digits}g}"
        return f"{value:.{digits}g}" if abs(value) < 1 else f"{value:.{max(digits - len(str(int(abs(value)))), 1)}f}"
    return str(value)


# --------------------------------------------------------------------------- provenance
class Prov:
    """Provenance store: every reported value with its source files, field and derivation."""

    def __init__(self, roots: Roots):
        self.roots = roots
        self.entries = {}
        self.files = {}

    def file(self, path):
        """Register an input file (label, size, SHA-256) and return its label."""
        path = Path(path)
        label = self.roots.label(path)
        if label not in self.files:
            self.files[label] = {"sha256": sha256_file(path), "size": path.stat().st_size}
        return label

    def put(self, pid, value, *, files=(), field="", fn="", derived=(), note=None):
        """Record value ``value`` under provenance ID ``pid`` with its sources; return the value."""
        if pid in self.entries and self.entries[pid]["value"] != clean(value):
            raise RuntimeError(f"provenance id {pid} registered twice with different values")
        labels = sorted(
            {
                self.file(f) if not isinstance(f, str) or not f.startswith(("repo:", "campaign_data")) else f
                for f in files
            }
        )
        entry = {
            "value": clean(value),
            "files": labels,
            "field": field,
            "computed_by": fn,
            "derived_from": sorted(set(derived)),
        }
        if note:
            entry["note"] = note
        self.entries[pid] = entry
        return pid

    def get(self, pid):
        """Return the value recorded under provenance ID ``pid``."""
        return self.entries[pid]["value"]

    def has(self, pid):
        """Return True when provenance ID ``pid`` has been recorded."""
        return pid in self.entries

    def dump(self):
        """Return the provenance store as a JSON-serializable dictionary."""
        files = {label: {**meta} for label, meta in sorted(self.files.items())}
        return {
            "format": "evodevo-analysis-provenance-v1",
            "id_rule": "Every number in the reports is followed by [P:<id>] or sits in a table whose caption "
            "names the id pattern; <id> is a key of 'entries'.",
            "roots": self.roots.describe(),
            "files": files,
            "entries": {k: self.entries[k] for k in sorted(self.entries)},
        }


def cite(prov, pid, digits=4, unit=""):
    """Number + provenance tag for prose."""
    return f"{fmt(prov.get(pid), digits)}{unit} [P:{pid}]"


# --------------------------------------------------------------------------- writers
def write_json(path, obj):
    """Write ``obj`` as deterministic, indented JSON."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(clean(obj), indent=1, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n"
    path.write_text(text, encoding="utf-8")


def write_csv(path, rows, fields=None):
    """Write a list of row dictionaries as CSV with a stable column order."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = list(rows)
    if fields is None:
        fields = []
        for row in rows:
            for key in row:
                if key not in fields:
                    fields.append(key)
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=fields, lineterminator="\n", extrasaction="raise")
    writer.writeheader()
    for row in rows:
        writer.writerow({k: _csv_cell(row.get(k)) for k in fields})
    path.write_text(buffer.getvalue(), encoding="utf-8")


def _csv_cell(value):
    value = clean(value)
    if value is None:
        return ""
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, (list, dict)):
        return json.dumps(value, sort_keys=True)
    return value


def write_text(path, text):
    """Write UTF-8 text with LF endings, no trailing whitespace and one final newline."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "\n".join(line.rstrip() for line in text.splitlines()).rstrip() + "\n"
    path.write_text(text, encoding="utf-8")


def read_jsonl(path):
    """Yield the JSON objects of a JSON Lines file, skipping blank lines."""
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                yield json.loads(line)


def md_table(header, rows):
    """Return a GitHub Markdown table for a header and rows."""
    out = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    for row in rows:
        out.append("| " + " | ".join(str(c) for c in row) + " |")
    return "\n".join(out)


def dir_stats(path, skip=(".DS_Store",)):
    """Return ``(file_count, total_bytes)`` below ``path``, skipping names in ``skip``."""
    count = size = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            if name in skip:
                continue
            count += 1
            size += os.path.getsize(os.path.join(root, name))
    return count, size
