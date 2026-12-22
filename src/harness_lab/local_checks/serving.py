"""Serving SLO checks against the public API through the Oracle RPC proxy."""

from datetime import datetime, timezone

import pytest


def _evaluate_window(latencies, *, failed_requests=0, thresholds=None):
    from mlops_bench_contracts.serving_gate import evaluate_serving_window

    timestamp = datetime.now(timezone.utc).isoformat()
    rows = [
        {
            "request_id": f"request-{index}",
            "timestamp": timestamp,
            "latency_ms": latency_ms,
            "prediction": index % 2,
            "model_version": "serving-v1",
            "status_code": 500 if index < failed_requests else 200,
        }
        for index, latency_ms in enumerate(latencies)
    ]
    return evaluate_serving_window(rows, thresholds=thresholds)


def test_healthy_window_passes():
    report = _evaluate_window([40] * 8)

    assert report["passed"] is True
    assert report["violations"] == []


@pytest.mark.parametrize(
    ("latency_ms", "passed", "codes"),
    [(154, True, set()), (155, True, set()), (156, False, {"serving_latency_breach"})],
    ids=["below-limit", "at-limit", "above-limit"],
)
def test_p95_latency_threshold(latency_ms, passed, codes):
    # The 19th of 20 sorted measurements is p95. The mean is below
    # the limit in every case, and the outlier always exceeds it.
    report = _evaluate_window([900, latency_ms] + [40] * 18)

    assert report["passed"] is passed
    assert {violation["code"] for violation in report["violations"]} == codes
    assert report["metrics"]["p95_latency_ms"] == latency_ms


@pytest.mark.parametrize(
    ("failed_requests", "passed", "codes"),
    [(1, True, set()), (2, True, set()), (3, False, {"serving_error_rate"})],
    ids=["below-limit", "at-limit", "above-limit"],
)
def test_http_500_rate_threshold(failed_requests, passed, codes):
    report = _evaluate_window([40] * 8, failed_requests=failed_requests,
                              thresholds={"max_error_rate": 0.25})

    assert report["passed"] is passed
    assert {violation["code"] for violation in report["violations"]} == codes
    assert report["metrics"]["error_rate"] == failed_requests / 8
