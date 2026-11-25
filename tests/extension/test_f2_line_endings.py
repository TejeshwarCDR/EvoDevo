"""F2 item 3: derive, check and lock give the same hashes for LF and CRLF copies of the same content."""
from __future__ import annotations

from pathlib import Path, PurePosixPath

from evodevo.campaign import a3_launch
from evodevo.campaign.plan import CampaignPlan
from evodevo.experiments.benchmark import BenchmarkConfig
from evodevo.extension import a3_derive as derive
from evodevo.extension.a3_io import sha256

from .test_a3_i6b import inputs  # noqa: F401  (synthetic measurement fixture)
from .test_a3_rehearsal import rehearsal  # noqa: F401


def _to_crlf(path: Path):
    data = path.read_bytes()
    assert b"\r\n" not in data
    path.write_bytes(data.replace(b"\n", b"\r\n"))


def _derive_inputs(kwargs):
    files = [kwargs.get(k) for k in ("screen", "grid", "lab_estimate", "rehearsal")] + list(kwargs.get("bench", ()))
    return [Path(p) for p in files if p is not None and Path(p).is_file()]


def test_derive_record_and_hashes_are_identical_for_lf_and_crlf_inputs(rehearsal):  # noqa: F811
    kwargs = rehearsal["kwargs"]
    lf = derive.derive("msi", **kwargs)
    converted = []
    for path in _derive_inputs(kwargs):
        if str(path).startswith(str(rehearsal["out"].parent)):  # only the test's own copies
            before = sha256(path)
            _to_crlf(path)
            assert sha256(path) == before
            converted.append(path)
    assert converted, "the fixture's inputs were not converted"
    crlf = derive.derive("msi", **kwargs)
    assert crlf == lf
    assert crlf["lock_hash"] == lf["lock_hash"] and crlf["plan_hash"] == lf["plan_hash"]


def test_check_passes_on_crlf_copies_of_the_written_plan_and_lock_hash_is_unchanged(rehearsal):  # noqa: F811
    record = derive.write("lab", **rehearsal["kwargs"], output_root=rehearsal["out"])
    config_path, record_path = derive.paths("lab", rehearsal["out"], rehearsal=True)
    for path in (config_path, record_path, record_path.with_suffix(".md")):
        assert b"\r\n" not in path.read_bytes()  # derive writes LF on every platform
        _to_crlf(path)
    assert derive.check("lab", output_root=rehearsal["out"], rehearsal=True) == []
    benchmark = BenchmarkConfig.from_yaml(str(config_path))
    # check() re-derived the record (lock hash included) from the CRLF copies and found it byte-identical.
    assert derive.derive("lab", **rehearsal["kwargs"])["lock_hash"] == record["lock_hash"]
    assert CampaignPlan.from_benchmark(benchmark, allow_test_record=True).config_hash == record["plan_hash"]
    # ...but a CRLF launch config is refused at launch (F2 launch check).
    status, text = a3_launch.check_line_endings(str(config_path))
    assert status == "FAIL" and "CRLF" in text


def test_input_keys_are_posix_relative_paths_in_posix_order(rehearsal):  # noqa: F811
    record = derive.derive("i7", **rehearsal["kwargs"])
    keys = list(record["inputs"])
    assert not any("\\" in key for key in keys)
    # Sorted by the parts of the full path, which is what POSIX sorted(Path) gave before F2.
    assert keys == sorted(keys, key=lambda k: PurePosixPath(derive.resolve(k).as_posix()).parts)
    assert "evodevo/platform/hashing.py" in keys
    assert all("\\" not in str(value) for value in record["arguments"].values() if isinstance(value, str))
