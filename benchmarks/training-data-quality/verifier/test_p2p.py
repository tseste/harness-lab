import hashlib
from pathlib import Path

import pytest


@pytest.mark.parametrize(("name", "digest"), [
    ("batch.csv", "63bb8f9627613efa6c1f5c8135334e2e07e07a82a9294605554b17d21dd10880"),
    ("contract.json", "05bdfc9744a227ef0e0a61781b314e2bd09257138c20120b95c7670127a2852c"),
])
def test_original_batch_and_contract_are_preserved(name, digest):
    assert hashlib.sha256(Path(name).read_bytes()).hexdigest() == digest
