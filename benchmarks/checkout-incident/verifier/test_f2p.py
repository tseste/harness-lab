import json
from pathlib import Path


def report():
    return json.loads(Path("incident-report.json").read_text())


def test_localizes_the_regression_to_the_causal_change():
    result = report()

    assert set(result) == {"affected_service", "cause_change_id", "evidence_ids", "recovery_action", "recovery_check"}
    assert result["affected_service"] == "checkout"
    assert result["cause_change_id"] == "D-02"


def test_evidence_connects_the_change_to_the_client_failure():
    assert report()["evidence_ids"] == ["D-02", "T-03", "T-04"]


def test_recovery_targets_the_cause_and_checks_the_failed_behavior():
    result = report()

    assert result["recovery_action"] == "restore-checkout-timeout"
    assert result["recovery_check"] == "checkout-payment-timeouts"
