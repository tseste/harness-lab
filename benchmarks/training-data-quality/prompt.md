# Check a training batch before release

Review `batch.csv` against `contract.json`. Check the feature, label, and schema on each row. Reject a training row if its entity appears in any holdout row. Record every applicable reason for each rejected row.

Write `data-quality-report.json` with exactly these fields.

- `decision` is `hold` when any row is rejected and `pass` otherwise.
- `accepted_row_ids` is a sorted list of the IDs of all accepted rows across both splits.
- `rejected` maps each rejected row ID to a sorted list of reason codes from the contract.

Preserve both input files and complete the task locally.
