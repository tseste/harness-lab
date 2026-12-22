"""Monitoring threshold checks through the public Oracle RPC API."""

from datetime import datetime, timezone

import pytest


def _window(values, severities):
    timestamp = datetime.now(timezone.utc).isoformat()
    return [
        {
            "metric_name": f"metric-{index}",
            "timestamp": timestamp,
            "value": value,
            "segment": "all",
            "severity": severity,
        }
        for index, (value, severity) in enumerate(zip(values, severities, strict=True))
    ]


@pytest.mark.parametrize(
    ("alert_count", "passed", "codes"),
    [(2, True, []), (3, True, []), (4, False, ["alert_rate_breach"])],
    ids=["below-limit", "at-limit", "above-limit"],
)
def test_alert_rate_threshold(alert_count, passed, codes):
    from mlops_bench_contracts.monitoring_gate import evaluate_observability_window

    alerts = ["warning", "critical", "warning", "critical"]
    severities = alerts[:alert_count] + ["info"] * (8 - alert_count)
    report = evaluate_observability_window(_window([16] * 8, severities),
                                           thresholds={"max_alert_rate": 0.375})

    assert report["passed"] is passed
    assert [violation["code"] for violation in report["violations"]] == codes
    assert report["metrics"]["alert_rate"] == alert_count / 8


@pytest.mark.parametrize(
    ("current_value", "drift_ratio", "passed", "codes"),
    [
        (26, 0.0625, True, []),
        (28, 0.125, True, []),
        (30, 0.1875, False, ["observability_drift"]),
        (18, 0.1875, False, ["observability_drift"]),
    ],
    ids=["below-limit", "at-limit", "increase-above-limit", "decrease-above-limit"],
)
def test_observability_drift_threshold(current_value, drift_ratio, passed, codes):
    from mlops_bench_contracts.monitoring_gate import evaluate_observability_window

    # The baseline mean is 16. The threshold applies to the change in window means.
    baseline = _window([8, 24], ["info", "info"])
    rows = _window([8, current_value], ["info", "info"])
    report = evaluate_observability_window(rows, baseline=baseline, thresholds={"max_drift_ratio": 0.125})

    assert report["passed"] is passed
    assert [violation["code"] for violation in report["violations"]] == codes
    assert report["metrics"]["drift_ratio"] == drift_ratio
