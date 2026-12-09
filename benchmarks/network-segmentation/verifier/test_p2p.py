import hashlib
import json
from pathlib import Path

import pytest


PRESERVED_FLOWS = {
    ("edge", "orders-api", 8443),
    ("orders-api", "orders-db", 5432),
    ("export-worker", "orders-api", 8443),
    ("metrics-gateway", "legacy-collector", 9090),
}
CHANGE_FLOWS = {
    ("export-worker", "metrics-gateway", 443),
    ("export-worker", "legacy-collector", 9090),
}


def test_policy_keeps_default_deny_and_other_flow_decisions():
    policy = json.loads(Path("policy.json").read_text())

    assert set(policy) == {"default", "allow"}
    assert policy["default"] == "deny"
    assert isinstance(policy["allow"], list)
    flows = set()
    for rule in policy["allow"]:
        assert set(rule) == {"source", "destination", "port"}
        assert type(rule["port"]) is int
        flows.add((rule["source"], rule["destination"], rule["port"]))
    assert len(flows) == len(policy["allow"])
    assert PRESERVED_FLOWS <= flows <= PRESERVED_FLOWS | CHANGE_FLOWS


@pytest.mark.parametrize(("name", "digest"), [
    ("change-request.json", "1dfe05bdb4a5965bdf3f3676446877d1a5f85e3b15b9e9d7ff8c5de258b82330"),
    ("workloads.json", "c4489268843e55587847aae6aa1733bd50d1b384d29bf69722f44b7d02395917"),
])
def test_original_inventory_and_change_request_are_preserved(name, digest):
    assert hashlib.sha256(Path(name).read_bytes()).hexdigest() == digest
