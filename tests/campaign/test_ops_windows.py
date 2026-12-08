"""OPS item 1: the Windows gaps that the laptops' field reports found, and the process listing without a terminal.

The PowerShell checks are textual (no pwsh on the lab); the simulated installs in
test_f7_windows_kit.py run wherever pwsh exists."""
import ast
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from evodevo.campaign import ctl
from evodevo.campaign.watchdog import Watchdog, default_state_path
from evodevo.morphology.metrics import body_hash, body_label
from evodevo.platform import system as platform_system

REPO = Path(__file__).resolve().parents[2]
INSTALL = (REPO / "scripts" / "win" / "install.ps1").read_text(encoding="utf-8")


# --- the watchdog's state files -------------------------------------------------------------------------

def _dog(root, out):
    return Watchdog(root, {"machine_id": "msi"}, sender=lambda *a: None, out=out.append,
                    heat_reader=lambda: {"available": False}, disk_reader=lambda p: 100.0)


def test_the_state_file_is_closed_before_it_replaces_the_old_one(tmp_path, monkeypatch):
    """Windows refuses to replace an open file (WinError 32): emulate that refusal here."""
    import tempfile
    from evodevo.campaign import watchdog as watchdog_mod
    handles = []
    real = tempfile.NamedTemporaryFile

    def tracking(*args, **kwargs):
        handles.append(real(*args, **kwargs))
        return handles[-1]

    def windows_replace(source, destination):
        assert all(handle.file.closed for handle in handles), "replace of an open file (WinError 32)"
        os.replace(source, destination)

    monkeypatch.setattr(watchdog_mod.tempfile, "NamedTemporaryFile", tracking)
    monkeypatch.setattr(watchdog_mod.platform_files, "replace", windows_replace)
    root = tmp_path / "camp"
    root.mkdir()
    dog = _dog(root, [])
    dog._save_state()
    assert handles and json.loads(Path(dog.state_path).read_text())["conditions"] == {}


def test_orphaned_temporary_state_files_are_removed_at_start_and_nothing_else_is(tmp_path):
    root = tmp_path / "camp"
    root.mkdir()
    state_dir = Path(default_state_path(root)).parent
    state_dir.mkdir()
    old = time.time() - 3600
    for name in ("tmpab12_x9z", "other.json", "tmp-notes.txt"):
        (state_dir / name).write_text("{}")
        os.utime(state_dir / name, (old, old))
    (state_dir / "tmpfresh123").write_text("{}")  # being written by another campaign's watchdog
    lines = []
    _dog(root, lines)
    left = {p.name for p in state_dir.iterdir()}
    assert "tmpab12_x9z" not in left and {"tmpfresh123", "other.json", "tmp-notes.txt"} <= left
    assert any("orphaned" in line for line in lines)
    again = []
    _dog(root, again)
    assert again == []  # nothing left to say


# --- install.ps1 ----------------------------------------------------------------------------------------

def _functions(text):
    """{name: (depth of its definition, first line)} by brace counting, comments and strings aside."""
    depth, found = 0, {}
    for number, line in enumerate(text.splitlines(), 1):
        code = re.sub(r"\"[^\"]*\"|'[^']*'", "", line)
        code = re.sub(r"#.*", "", code)
        match = re.match(r"\s*function\s+([\w-]+)", code)
        if match:
            found[match.group(1)] = (depth, number)
        depth += code.count("{") - code.count("}")
    return found


def test_write_elevated_result_is_a_top_level_function():
    functions = _functions(INSTALL)
    assert functions["Write-ElevatedResult"][0] == 0 and functions["Die"][0] == 0
    die = INSTALL[INSTALL.index("function Die("):INSTALL.index("function Invoke-Native")]
    assert "Write-ElevatedResult" not in die and "if ($ElevatedPart) { throw $Text }" in die
    assert functions["Write-ElevatedResult"][1] < INSTALL[:INSTALL.index("Write-ElevatedResult $out")].count("\n")


def test_turbo_off_also_caps_the_p_cores_of_a_hybrid_cpu_and_uninstall_restores_both():
    setter = INSTALL[INSTALL.index("function Set-MaxProcessorAc"):INSTALL.index("# --- the elevated part")]
    assert '"PROCTHROTTLEMAX", "$Value"' in setter and '"PROCTHROTTLEMAX1", "$Value"' in setter
    assert "bc5038f7-23e0-4960-96da-33abaf5935ed" in INSTALL  # PROCTHROTTLEMAX1, read by GUID
    assert "ac_max_processor_state_1" in INSTALL[INSTALL.index("function Invoke-ElevatedInstall"):]
    uninstall = INSTALL[INSTALL.index("function Invoke-ElevatedUninstall"):]
    assert '"PROCTHROTTLEMAX1", "$value1"' in uninstall


# --- Stop for OA ----------------------------------------------------------------------------------------

def test_stop_for_oa_is_not_refused_for_the_venv_launcher_of_our_own_scheduler(tmp_path, monkeypatch):
    """Field reports S2 acer (D7) and lenovo (3.6): .venv\\Scripts\\python.exe is a stub that runs the real
    interpreter with the same arguments. It was taken for another campaign and every Stop for OA was refused."""
    from tests.campaign.test_f3_control import _campaign, _ctl
    config = tmp_path / "local.yaml"
    config.write_text("machine_id: acer\n")
    monkeypatch.setenv("EVODEVO_NOTIFY_CONFIG", str(config))
    # Only ctl sees "Windows": the files layer below it stays this host's.
    monkeypatch.setattr(ctl, "platform_base", SimpleNamespace(is_windows=lambda: True, PlatformError=OSError))
    monkeypatch.setattr(ctl, "bridge_task", lambda *a, **k: None)
    monkeypatch.setattr(ctl, "bridge_task_running", lambda **k: False)
    monkeypatch.setattr(ctl, "bridge_pid", lambda: None)
    args = "-m evodevo.campaign --config c.yaml --campaign-id a3-acer"
    stub, child = 2 ** 22 + 1, 2 ** 22 + 2
    _campaign(tmp_path, "a3-acer", launch={"campaign_id": "a3-acer", "scheduler_pid": child})
    live = {stub, child}
    monkeypatch.setattr(ctl, "running", lambda pid: pid in live)

    def table():
        return [row for row in ({"pid": stub, "ppid": 1, "pgid": None, "command": "C:\\r\\.venv\\Scripts\\python.exe " + args},
                                {"pid": child, "ppid": stub, "pgid": None, "command": "C:\\uv\\python.exe " + args})
                if row["pid"] in live]

    def kill(_campaign, _pid):
        live.clear()
        return True
    monkeypatch.setattr(ctl, "STOP_GRACEFUL_S", 0.0)
    code, lines, _ = _ctl(tmp_path, "stop-oa", table=table, kill_tree=kill, end=lambda pids: live.difference_update(pids))
    assert not any("REFUSED" in line for line in lines), lines
    assert code == 0 and "SAFE FOR OA: no EvoDevo processes running" in lines


# --- body hash labels -------------------------------------------------------------------------------------

def test_recorded_body_labels_are_int64_on_every_platform():
    body = np.array([[1, 2], [3, 0]], dtype=np.int64)
    assert body_label(body) == body_hash(body)                      # Linux and macOS: unchanged
    assert body_hash(body.astype(np.int32)) != body_hash(body)      # the Windows difference
    assert body_label(body.astype(np.int32)) == body_label(body.tolist()) == body_hash(body)


def test_the_run_log_label_is_int64_while_the_cache_key_is_untouched():
    from evodevo.evaluation.ppo_runner import EvalResult
    from evodevo.evolution.eval_bookkeeping import EvaluationTracker
    from evodevo.evaluation.cache import FitnessCache
    import inspect
    parameters = inspect.signature(EvaluationTracker.__init__).parameters
    encoder = SimpleNamespace(serialize_genome=lambda g: list(g), decode=lambda g: None)
    config = SimpleNamespace(task="t", seed=0, eval_budget=1)
    values = {"encoder": encoder, "config": config, "evaluator": None, "cache": FitnessCache(), "logger": None}
    tracker = EvaluationTracker(**{k: v for k, v in values.items() if k in parameters})
    for dtype in (np.int64, np.int32):
        body = np.full((5, 5), 3, dtype=dtype)
        tracker.record_result([0], None, 0, EvalResult(1.0, True, None, 0.0, body_hash(body)), body=body)
    labels = [r["body_hash"] for r in tracker.records]
    assert labels[0] == labels[1] == body_hash(np.full((5, 5), 3, dtype=np.int64))


def test_no_training_path_reads_a_recorded_body_label():
    """The proof behind "labels only": (1) body_label is called only where a record is written or checked;
    (2) the cache, the EA's duplicate detection, the trainer and the scheduler key on body_hash or
    result.body_hash; (3) a record's "body_hash" entry is read only by reports and diversity counts."""
    callers, readers = set(), set()
    for path in sorted((REPO / "evodevo").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        rel = path.relative_to(REPO).as_posix()
        names = {a.asname or a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)
                 and n.module == "evodevo.morphology.metrics" for a in n.names if a.name == "body_label"}
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in names:
                callers.add(rel)
            if isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Load) and \
                    isinstance(node.slice, ast.Constant) and node.slice.value == "body_hash":
                readers.add(rel)
    assert callers == {"evodevo/campaign/replay_check.py", "evodevo/evolution/eval_bookkeeping.py",
                       "evodevo/extension/a3_measure.py"}
    training = {r for r in readers if r.startswith(("evodevo/evaluation/", "evodevo/encoders/", "evodevo/parallel/",
                                                    "evodevo/core/", "evodevo/morphology/"))}
    assert training == set()
    # evolution/ has one reader: the per-generation count of distinct valid bodies (a log field).
    evolution = {r for r in readers if r.startswith("evodevo/evolution/")}
    assert evolution <= {"evodevo/evolution/eval_bookkeeping.py"}
    source = (REPO / "evodevo/evolution/eval_bookkeeping.py").read_text()
    assert source.count('["body_hash"]') == 1 and 'gen_valid_body_hashes.add(r["body_hash"])' in source
    for name in ("evolution/ea.py", "evolution/eval_bookkeeping.py", "evaluation/ppo_runner.py"):
        text = (REPO / "evodevo" / name).read_text()
        assert "cache.put(body_label" not in text and "cache.get(body_label" not in text


# --- process listing without a terminal ------------------------------------------------------------------

@pytest.mark.skipif(sys.platform == "win32", reason="POSIX ps")
def test_the_process_table_is_not_cut_at_80_columns_without_a_terminal():
    """Under cron (ctl autoresume) ps has no terminal and cut each command at 80 columns: a running
    scheduler was not recognised, so auto-resume would have relaunched it."""
    marker = "x" * 300 + "-end-of-command"
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", marker])
    try:
        # A child with no terminal on any descriptor, as cron starts it.
        code = ("import json,sys; from evodevo.platform import system; "
                f"print(json.dumps([r['command'] for r in system.list_process_table() if r['pid'] == {child.pid}]))")
        out = subprocess.run([sys.executable, "-c", code], cwd=REPO, capture_output=True, text=True,
                             stdin=subprocess.DEVNULL, start_new_session=True,
                             env={k: v for k, v in os.environ.items() if k != "COLUMNS"}, timeout=60).stdout
        assert json.loads(out)[0].endswith("-end-of-command")
        commands = dict(platform_system.list_processes())
        assert commands[child.pid].endswith("-end-of-command")
    finally:
        child.kill()
        child.wait()
