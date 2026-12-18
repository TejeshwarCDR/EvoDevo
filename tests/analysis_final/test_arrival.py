import json

import pytest

from evodevo.analysis.final.common import Prov, Roots, sha256_file
from evodevo.analysis.final.integrity import plan_hash
from evodevo.analysis.final.slots import RECORDS, inventory
from evodevo.analysis.final.summary import build_slots


@pytest.fixture
def transfer(tmp_path):
    cid = "a3-lab"
    repo = tmp_path / "repo"
    record = repo / "docs/campaign_prep/a3" / RECORDS[cid]
    record.parent.mkdir(parents=True)
    campaign = tmp_path / "transfer" / cid
    run = campaign / "runs/direct_v/Walker-v0/grid_5/seed_0"
    run.mkdir(parents=True)
    plan = {"synthetic": True}
    manifest = {"campaign_id": cid, "status": "complete", "config_hash": plan_hash(plan), "plan": plan}
    (campaign / "manifest.json").write_text(json.dumps(manifest))
    (campaign / "journal.jsonl").write_text('{"result":{"completed":true}}\n')
    (run / "run_log.jsonl").write_text('{"synthetic":true}\n')
    (run / "run_final.json").write_text('{"complete":true,"evaluations_used":1,"eval_budget":1}')
    (campaign / "TRANSFER_EXCLUDES.txt").write_text("# Files omitted on purpose\npolicies/example.zip\n")
    record.write_text(
        json.dumps(
            {
                "units": {},
                "campaign_spec": {
                    "design": {
                        "phases": [
                            {
                                "task": "Walker-v0",
                                "id": "synthetic",
                                "runs": [{"arm": "direct_v", "seed": 0, "config": {"eval_budget": 1, "grid_size": 5}}],
                            }
                        ]
                    }
                },
            }
        )
    )
    checksums = {
        path.relative_to(campaign).as_posix(): sha256_file(path) for path in campaign.rglob("*") if path.is_file()
    }
    checksums["policies/example.zip"] = "0" * 64
    (campaign / "mirror_checksums.json").write_text(json.dumps({"checksums": checksums}))
    return cid, repo, campaign, run


def read_inventory(transfer, arrived=True):
    cid, repo, campaign, _ = transfer
    provenance = Prov(Roots([repo, campaign.parent], repo))
    return inventory(cid, [campaign] if arrived else [], repo, provenance)


def test_pending_to_complete(transfer):
    cid = transfer[0]
    pending = {key: {"status": "PENDING"} for key in RECORDS}
    pending[cid] = read_inventory(transfer, arrived=False)
    assert build_slots(pending)["E2"]["status"] == "PENDING"
    pending[cid] = read_inventory(transfer)
    assert pending[cid]["excluded"] == ["policies/example.zip"]
    assert pending[cid]["path_label"] == "campaign_data:a3-lab"
    assert all(check["pass"] for check in pending[cid]["checks"])
    statuses = build_slots(pending)
    assert statuses["E2"]["status"] == statuses["P3'"]["status"] == "COMPLETE"
    assert statuses["E2_post_run"]["status"] == statuses["H1"]["status"] == "PENDING"


@pytest.mark.parametrize(
    "problem,failed_check",
    [
        ("checksum", "Every non-excluded file matches the shipped mirror"),
        ("extra", "Every non-excluded file matches the shipped mirror"),
        ("missing", "Every non-excluded file matches the shipped mirror"),
        ("journal", "Journal records zero failed trainings"),
        ("missing_journal", "Journal records zero failed trainings"),
        ("hash", "Plan re-hashes to manifest config_hash"),
        ("manifest", "Manifest is complete"),
        ("run", "Every registered run is complete"),
    ],
)
def test_reject_incomplete_transfer(transfer, problem, failed_check):
    _, _, campaign, run = transfer
    manifest = campaign / "manifest.json"
    journal = campaign / "journal.jsonl"
    if problem == "checksum":
        (run / "run_log.jsonl").write_text("changed\n")
    elif problem == "extra":
        (campaign / "unexpected.txt").write_text("unlisted\n")
    elif problem == "missing":
        (campaign / "TRANSFER_EXCLUDES.txt").write_text("")
    elif problem == "journal":
        journal.write_text('{"result":{"completed":false}}\n')
    elif problem == "missing_journal":
        journal.unlink()
    elif problem in ("hash", "manifest"):
        value = json.loads(manifest.read_text())
        if problem == "hash":
            value["config_hash"] = "0" * 64
        else:
            value["status"] = "running"
        manifest.write_text(json.dumps(value))
    else:
        (run / "run_final.json").write_text('{"complete":false,"evaluations_used":0}')
    result = read_inventory(transfer)
    assert result["status"] == "PRESENT_INCOMPLETE"
    assert {"check": failed_check, "pass": False} in result["checks"]
