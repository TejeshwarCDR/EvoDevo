"""Skip markers for tests that read the maintainer's git-ignored campaign records.

A fresh clone has neither file, so these tests skip there with the reason below; in a checkout
that holds the records they run as usual. Nothing else about the tests changes.
"""

from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
ORIGINAL_MANIFEST = "results/campaign/20260930T044002Z/manifest.json"
FINAL_ESTIMATE = "results/campaign_prep/final_estimate/final_estimate.json"

ORIGINAL_MANIFEST_REASON = (
    f"needs {ORIGINAL_MANIFEST} (original E1 campaign, git-ignored); "
    "extract the data package into the repository root to run it (DATA.md)"
)
FINAL_ESTIMATE_REASON = (
    f"needs {FINAL_ESTIMATE}, the git-ignored pre-launch estimate the campaign plan reads; "
    "it exists only in the maintainer's checkout"
)

needs_original_manifest = pytest.mark.skipif(
    not (REPO / ORIGINAL_MANIFEST).is_file(), reason=ORIGINAL_MANIFEST_REASON
)
needs_final_estimate = pytest.mark.skipif(not (REPO / FINAL_ESTIMATE).is_file(), reason=FINAL_ESTIMATE_REASON)


def skip_without_original_manifest():
    """Skip the calling fixture or test when the original campaign manifest is absent."""
    if not (REPO / ORIGINAL_MANIFEST).is_file():
        pytest.skip(ORIGINAL_MANIFEST_REASON)
