import json

import pytest

from evodevo.analysis.final.__main__ import main
from evodevo.analysis.final.index import BEGIN, END, refresh_readme


@pytest.mark.parametrize("newline", [b"\n", b"\r\n"])
def test_readme_only_replaces_marker_body(tmp_path, newline):
    summary = tmp_path / "summary.json"
    summary.write_text(json.dumps({"experiments": {"E1": {"status": "COMPLETE"}, "E2": {"status": "PENDING"}}}))
    readme = tmp_path / "README.md"
    before = b"# Existing header" + newline + BEGIN.encode()
    after = END.encode() + newline + b"preserve trailing content  "
    readme.write_bytes(before + newline + b"stale" + newline + after)

    assert main(["readme", "--summary", str(summary), "--readme", str(readme)]) == 0
    data = readme.read_bytes()
    assert data.startswith(before + newline)
    assert data.endswith(newline + after)
    assert b"| E1 | COMPLETE |" in data
    assert b"| E2 | PENDING |" in data
    refresh_readme(summary, readme)
    assert readme.read_bytes() == data


@pytest.mark.parametrize("content", [BEGIN, END + BEGIN, BEGIN + BEGIN + END])
def test_invalid_markers_leave_file_untouched(tmp_path, content):
    readme = tmp_path / "README.md"
    readme.write_text(content)
    summary = tmp_path / "summary.json"
    summary.write_text('{"experiments":{}}')
    with pytest.raises(ValueError, match="results markers"):
        refresh_readme(summary, readme)
    assert readme.read_text() == content
