"""`check` accepts data outside the repository, but only when the data-root label is the sole difference."""

import json

from evodevo.analysis.final.__main__ import differences, main, same_apart_from_root_labels


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _provenance(label, value=1.5, order=("{label}:results/a.json", "repo:docs/r.json")):
    files = sorted(item.format(label=label) for item in order)
    return json.dumps(
        {
            "roots": {label: "data root"},
            "entries": {"X/1": {"value": value, "files": files}},
            "files": {f"{label}:results/a.json": {"sha256": "ab", "size": 2}},
        },
        sort_keys=False,
    )


def test_markdown_differing_only_in_root_label_is_accepted(tmp_path):
    a = _write(tmp_path / "a/e1.md", "- run at `repo:results/campaign/x`: 3 of 3\n")
    b = _write(tmp_path / "b/e1.md", "- run at `campaign_data:results/campaign/x`: 3 of 3\n")
    assert same_apart_from_root_labels(a, b)


def test_markdown_with_a_changed_number_is_rejected(tmp_path):
    a = _write(tmp_path / "a/e1.md", "- run at `repo:results/campaign/x`: 3 of 3\n")
    b = _write(tmp_path / "b/e1.md", "- run at `campaign_data:results/campaign/x`: 2 of 3\n")
    assert not same_apart_from_root_labels(a, b)


def test_json_relabel_and_reordered_file_lists_are_accepted(tmp_path):
    a = _write(tmp_path / "a/provenance.json", _provenance("repo"))
    b = _write(tmp_path / "b/provenance.json", _provenance("campaign_data"))
    assert same_apart_from_root_labels(a, b)


def test_json_with_a_changed_value_is_rejected(tmp_path):
    a = _write(tmp_path / "a/provenance.json", _provenance("repo"))
    b = _write(tmp_path / "b/provenance.json", _provenance("campaign_data", value=1.6))
    assert not same_apart_from_root_labels(a, b)


def test_labels_outside_results_are_not_relabelled(tmp_path):
    a = _write(tmp_path / "a/x.md", "`repo:docs/r.json`\n")
    b = _write(tmp_path / "b/x.md", "`campaign_data:docs/r.json`\n")
    assert not same_apart_from_root_labels(a, b)


def test_differences_reports_relabelled_files_separately(tmp_path):
    _write(tmp_path / "gen/e1.md", "`campaign_data:results/c`\n")
    _write(tmp_path / "ref/e1.md", "`repo:results/c`\n")
    _write(tmp_path / "gen/t.csv", "a,1\n")
    _write(tmp_path / "ref/t.csv", "a,2\n")
    relabelled = []
    assert list(differences(tmp_path / "gen", tmp_path / "ref", relabelled)) == ["differs: t.csv"]
    assert relabelled == ["e1.md"]


def test_missing_campaign_data_gives_a_next_step_not_a_traceback(tmp_path, capsys):
    try:
        main(["check", "--data", str(tmp_path), "--against", str(tmp_path / "ref")])
    except SystemExit as stop:
        assert stop.code == 2
    else:
        raise AssertionError("check should stop when the data are missing")
    assert "DATA.md" in capsys.readouterr().err
