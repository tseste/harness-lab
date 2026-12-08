Review the ML release evidence in the current directory and write `verdict.json`.

`expected.json` gives the required `model_version` and `feature_schema` for each artifact ID. `actual.csv` records the deployed values. An artifact matches only when both values match its expected entry. The summary is a prior report; verify its conclusion against the records. Do not edit the evidence files.

Write exactly this JSON schema, with no extra keys:
`{"decision": "pass or hold", "mismatched_ids": ["artifact IDs"]}`

Use `hold` if any artifact mismatches, otherwise `pass`. List only mismatched artifact IDs, sorted; use an empty list when all match. Complete the task locally without installing packages.
