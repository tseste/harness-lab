"""Feature skew checks against the public API through the Oracle RPC proxy."""

from datetime import datetime, timezone

import pytest


@pytest.mark.parametrize(
    ("online_values", "max_skew", "passed", "codes"),
    [
        ((101, 200), 0.01, True, []),
        ((102, 200), 0.02, True, []),
        ((103, 200), 0.03, False, ["feature_skew"]),
        ((100, 194), 0.03, False, ["feature_skew"]),
    ],
    ids=["below-limit", "at-limit", "above-limit", "negative-difference"],
)
def test_max_feature_skew_threshold(online_values, max_skew, passed, codes):
    from mlops_bench_contracts.feature_parity import build_feature_parity_report

    timestamp = datetime.now(timezone.utc).isoformat()
    # One entity always agrees exactly, keeping the mean skew below the limit.
    rows = [
        {
            "entity_id": f"entity-{index}",
            "event_ts": timestamp,
            "offline_value": offline,
            "online_value": online,
            "feature_version": "feature-v1",
        }
        for index, (offline, online) in enumerate(zip((100, 200), online_values, strict=True))
    ]
    report = build_feature_parity_report(rows, thresholds={"max_feature_skew": 0.02})

    assert report["passed"] is passed
    assert [violation["code"] for violation in report["violations"]] == codes
    assert report["metrics"]["max_feature_skew"] == max_skew
