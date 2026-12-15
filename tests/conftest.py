"""Suite hygiene for the repository-root campaign completion marker."""
from pathlib import Path

import pytest


@pytest.fixture(scope="session", autouse=True)
def preserve_root_completion_marker():
    """Campaign integration tests must not leave a synthetic root marker.

    A genuine marker that pre-dates testing is restored byte-for-byte.
    """
    marker = Path(__file__).resolve().parents[1] / "CAMPAIGN_COMPLETE.txt"
    original = marker.read_bytes() if marker.exists() else None
    yield
    if original is None:
        marker.unlink(missing_ok=True)
    else:
        marker.write_bytes(original)


@pytest.fixture(autouse=True)
def governor_off_unless_asked(monkeypatch):
    """F4: the heat/rest/day-night/battery/RAM governor defaults to on for real
    Amendment 3 machines. Tests written before F4 assume every worker runs, and a
    governor here would follow this Mac's clock, battery and RAM; so the suite's
    default is off, and the F4 tests turn it on (``governor: {enabled: true}``)."""
    from evodevo.campaign import localcfg
    monkeypatch.setitem(localcfg.GOVERNOR_DEFAULTS, "enabled", False)


@pytest.fixture
def registration_3_1(tmp_path_factory, monkeypatch):
    """The registration as it was before Amendment 3.2, for tests of the 3.1 mechanics (screens inside a
    campaign, laptop allocations, E4) that 3.2 does not use but the code still has."""
    import json
    from evodevo.extension import a3_units
    value = json.loads(a3_units.REGISTRATION.read_text(encoding="utf-8"))
    value.pop("3.2", None)
    value.pop("3.3", None)
    path = tmp_path_factory.mktemp("registration") / "a3_registration.json"
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
    monkeypatch.setattr(a3_units, "REGISTRATION", path)
    return path


@pytest.fixture
def registration_3_2(tmp_path_factory, monkeypatch):
    """The registration as it was before Amendment 3.3, for tests of the 3.2 rules against a 3.2 ledger."""
    import json
    from evodevo.extension import a3_units
    value = json.loads(a3_units.REGISTRATION.read_text(encoding="utf-8"))
    value.pop("3.3", None)
    path = tmp_path_factory.mktemp("registration") / "a3_registration.json"
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
    monkeypatch.setattr(a3_units, "REGISTRATION", path)
    return path
