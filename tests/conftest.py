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
