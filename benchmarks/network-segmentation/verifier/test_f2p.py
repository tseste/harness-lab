import json
from pathlib import Path


def test_export_worker_can_reach_the_new_gateway():
    policy = json.loads(Path("policy.json").read_text())
    assert {"source": "export-worker", "destination": "metrics-gateway", "port": 443} in policy["allow"]


def test_export_worker_no_longer_reaches_the_retired_destination():
    policy = json.loads(Path("policy.json").read_text())
    assert {"source": "export-worker", "destination": "legacy-collector", "port": 9090} not in policy["allow"]
