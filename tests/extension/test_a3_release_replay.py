"""The release replay accepts only the reviewed inventory differences."""

import json
from pathlib import Path

import pytest

from evodevo.experiments.benchmark import BenchmarkConfig
from evodevo.extension import a3_alloc


@pytest.mark.parametrize(
    ("name", "message"),
    [
        ("docs/campaign_prep/a3/AMENDMENT_3_3.md", "A3 input changed"),
        ("evodevo/extension/a3_alloc.py", "A3 input changed"),
        ("evodevo/core/factors.py", "A3 input changed"),
        ("evodevo/analysis/final/__init__.py", "differs from canonical derivation"),
    ],
)
def test_frozen_record_rejects_unreviewed_input_digest(monkeypatch, name, message):
    config_path, record_path = a3_alloc.paths("lab")
    record = json.loads(record_path.read_text())
    benchmark = BenchmarkConfig.from_yaml(str(config_path))
    file_hash = a3_alloc.sha256
    changed = a3_alloc.ROOT / name

    def hash_with_drift(path):
        return "0" * 64 if Path(path) == changed else file_hash(path)

    monkeypatch.setattr(a3_alloc, "sha256", hash_with_drift)
    assert a3_alloc.check("lab", revision=1)
    with pytest.raises(a3_alloc.AllocError, match=message):
        a3_alloc.verify_record(benchmark, record, record_path)


def test_changed_record_cannot_use_release_replay():
    _, path = a3_alloc.paths("lab")
    record = json.loads(path.read_text())

    assert a3_alloc._release_replay(record) is not None
    changed = {**record, "rules_applied": [*record["rules_applied"], "unregistered change"]}
    assert a3_alloc._release_replay(changed) is None
