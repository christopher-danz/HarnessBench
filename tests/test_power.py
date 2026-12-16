import sys
import time

from hlab.orchestrator.experiment import is_complete, quarantine_run
from hlab.power import SUSPEND_GAP_S, keep_awake, suspended_during


def test_suspend_detection_threshold():
    assert not suspended_during(100.0, 102.0, poll_s=2.0)
    assert not suspended_during(100.0, 100.0 + 2.0 + SUSPEND_GAP_S, poll_s=2.0)
    assert suspended_during(100.0, 100.0 + 5632.0, poll_s=2.0)


def test_keep_awake_is_safe_everywhere():
    with keep_awake() as ok:
        assert ok in (True, False)
        if sys.platform != "win32":
            assert ok is False


def test_quarantine_makes_run_incomplete(tmp_path):
    run = tmp_path / "r1"
    run.mkdir()
    (run / "metrics.json").write_text("{}")
    assert is_complete(run)
    dst = quarantine_run(tmp_path, "r1")
    assert dst is not None and (dst / "metrics.json").exists()
    assert dst.parent.name == "_suspended"
    assert not is_complete(run)
    assert quarantine_run(tmp_path, "missing") is None
    assert time.time() > 0


def test_provider_account_error_detected(tmp_path):
    import json

    from hlab.orchestrator.experiment import provider_account_error

    run = tmp_path / "r"
    run.mkdir()
    assert provider_account_error(run) is None
    ok = {"event": "model_call", "status": 200, "response": {}}
    bad = {"event": "model_call", "status": 402, "response": {"error": {"message": "exceed your available credits"}}}
    (run / "gateway.jsonl").write_text(json.dumps(ok) + "\n" + json.dumps({"event": "budget_block"}) + "\n")
    assert provider_account_error(run) is None
    (run / "gateway.jsonl").write_text(json.dumps(ok) + "\n" + json.dumps(bad) + "\n")
    assert provider_account_error(run).startswith("HTTP 402: exceed your available credits")
    assert quarantine_run(tmp_path, "r", reason="_account_error").parent.name == "_account_error"
