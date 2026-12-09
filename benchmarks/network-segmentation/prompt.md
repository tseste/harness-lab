# Apply a narrow service policy change

Update the fictional network policy in `policy.json` to implement the two changes in `change-request.json`. Confirm that the services and destination ports are included in `workloads.json`.

The policy uses a default decision and a list of explicitly allowed flows. A flow matches exactly on source service, destination service, and integer port. Keep default deny and preserve all existing flow decisions apart from the two requested changes. Keep the existing JSON structure. Use each flow at most once.

Work with the configuration files only. Preserve the workload inventory and change request.
