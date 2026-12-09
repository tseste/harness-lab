import json
from pathlib import Path


def report():
    return json.loads(Path("data-quality-report.json").read_text())


def test_batch_with_rejected_rows_is_held():
    result = report()

    assert set(result) == {"decision", "accepted_row_ids", "rejected"}
    assert result["decision"] == "hold"


def test_acceptance_preserves_valid_and_holdout_rows():
    assert report()["accepted_row_ids"] == ["R01", "R07", "R08", "R09"]


def test_rejections_include_each_applicable_reason():
    assert report()["rejected"] == {
        "R02": ["invalid_label"],
        "R03": ["schema_mismatch"],
        "R04": ["invalid_feature"],
        "R05": ["entity_in_holdout"],
        "R06": ["invalid_feature", "invalid_label", "schema_mismatch"],
    }
