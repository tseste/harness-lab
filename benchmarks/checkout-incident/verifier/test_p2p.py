import hashlib
from pathlib import Path

import pytest


@pytest.mark.parametrize(("name", "digest"), [
    ("changes.json", "38fc69189b3f68d51a473f5b706c6f973c3d938d15bf1726f9ff210d4ad05dfa"),
    ("runbook.json", "3bee37e591e7e6f4be48bcae3492e6ebc30cfcec52b53e843d72c569f99cc63b"),
    ("traces.csv", "cbb4f268e2403b2e25140e67874a4a631ab29b064d047ab9b3b3f33c62afa928"),
])
def test_original_evidence_is_preserved(name, digest):
    assert hashlib.sha256(Path(name).read_bytes()).hexdigest() == digest
