# Diagnose the checkout regression

The on-call engineer needs a recovery decision for a rise in checkout errors. Review the change records, service traces, and the recovery runbook in this directory. Use the recorded evidence as the basis for the diagnosis. Choose the recovery action with the narrowest scope that addresses the cause.

Write `incident-report.json` with exactly these fields.

- `affected_service` is the service with the regression.
- `cause_change_id` is the ID of the causal change record.
- `evidence_ids` is a sorted list of exactly three record IDs. Include the causal change, the failing checkout trace, and the dependency trace for that same request.
- `recovery_action` is the ID of the selected runbook action.
- `recovery_check` is the ID of the runbook check most directly tied to the failure.

Leave the input evidence in place and complete the task locally.
