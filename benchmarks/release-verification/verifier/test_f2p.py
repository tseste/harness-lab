"""Hidden output checks; the solver never receives this directory."""
import json
from pathlib import Path


def _verdict():
    return json.loads(Path("verdict.json").read_text())


def test_release_is_held_despite_the_prior_summary():
    verdict = _verdict()
    assert set(verdict) == {"decision", "mismatched_ids"}
    assert verdict["decision"] == "hold"


def test_only_the_inconsistent_artifact_is_reported():
    assert _verdict()["mismatched_ids"] == ["risk-model"]
