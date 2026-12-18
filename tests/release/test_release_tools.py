"""Unit tests for the release tooling under scripts/ (no data, no network)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]


def load(name: str, relative: str):
    """Import a script module by path."""
    sys.path.insert(0, str((REPO / relative).parent))
    spec = importlib.util.spec_from_file_location(name, REPO / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


links = load("check_links", "scripts/ci/check_links.py")
release_check = load("release_check", "scripts/release/release_check.py")
refresh_replay = load("refresh_replay", "scripts/release/refresh_replay.py")


@pytest.mark.parametrize(
    ("heading", "slug"),
    [
        ("Install and verify", "install-and-verify"),
        ("E1 · Locomotion", "e1--locomotion"),
        (
            "Sensitivity to the Holm family (flagged in earlier analysis)",
            "sensitivity-to-the-holm-family-flagged-in-earlier-analysis",
        ),
        ("`direct_v` arm", "direct_v-arm"),
    ],
)
def test_github_slug_matches_github_anchor_rules(heading, slug):
    assert links.github_slug(heading) == slug


def test_link_checker_reports_missing_targets_and_anchors(tmp_path, monkeypatch):
    (tmp_path / "a.md").write_text("# Title\n\n[ok](b.md#part) [bad](b.md#nope) [gone](c.md)\n")
    (tmp_path / "b.md").write_text("# Part\n")
    monkeypatch.setattr(links, "REPO", tmp_path)
    problems = links.check_file("a.md", {"a.md", "b.md"})
    assert problems == ["a.md: missing anchor 'b.md#nope'", "a.md: missing target 'c.md'"]


def test_links_inside_code_are_ignored():
    text = "```\n[x](missing.md)\n```\nand `[y](missing.md)`\n"
    assert links.links_in(text) == []


@pytest.mark.parametrize(
    "message",
    [
        "Fix\n\nCo-" + "authored-by: Someone <x@example.org>",
        "Fix\n\nGenerated " + "with [Claude Code](https://example.org)",
        "Done by an AI " + "agent (Codex)",
        "noreply@" + "anthropic.com",
    ],
)
def test_attribution_markers_are_detected(message):
    assert release_check.ATTRIBUTION.search(message)


@pytest.mark.parametrize("message", ["docs: merge OPS into OPERATIONS", "test: name the exact platform requirement"])
def test_ordinary_commit_subjects_pass(message):
    assert not release_check.ATTRIBUTION.search(message)


def test_frozen_pathspecs_cover_the_registered_records():
    specs = " ".join(release_check.FROZEN_PATHSPECS)
    for needle in (
        "evodevo/campaign",
        "scripts/win",
        "results",
        "AMENDMENT_",
        "_DECISIONS.json",
        "a3_registration.json",
        "ledger",
        "ENV_MAC.md",
        "ANALYSIS_NOTE_A3_3a.md",
    ):
        assert needle in specs


def test_unknown_gate_names_are_rejected():
    parser = release_check.argparse.ArgumentParser()
    with pytest.raises(SystemExit):
        release_check.parse_gate_list("frozen,nonsense", parser)
    assert release_check.parse_gate_list("frozen, tests", parser) == {"frozen", "tests"}


def test_results_gate_skips_without_data(tmp_path):
    args = release_check.argparse.Namespace(data=[str(tmp_path)])
    status, detail = release_check.gate_results(args)
    assert status == "SKIP" and "DATA.md" in detail


def test_replay_policy_only_lists_final_analysis_sources():
    policy = json.loads((REPO / "evodevo/extension/a3_release_replay.json").read_text())
    assert all(path.startswith(refresh_replay.PREFIX) for path in policy["additions"])
    assert set(policy["records"]) == {"a3-lab", "a3-lab-wx", "a3-lab2", "a3-lab2-post"}
