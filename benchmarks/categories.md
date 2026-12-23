# Benchmark coverage

The Engineering Index contains eleven tasks across nine families and three pinned releases. The three Oracle MLOps gates form one family. [Harness Lab release](index/harness-lab.json) · [Oracle MLOps-Bench subset](index/mlops-bench.json) · [Terminal-Bench 2.0 subset](index/terminal-bench-2.json)

| Area | Tasks / families | Indexed coverage | Gaps |
| --- | ---: | --- | --- |
| Engineering | 9 / 7 | API backward compatibility, incident diagnosis, network policy, training data quality, model release verification, serving, feature parity, monitoring, and log parsing. [Individual problems](README.md#individual-problems) | Schema migrations, realistic deployment and rollback, routing and DNS troubleshooting, model training and selection. |
| Science | 1 / 1 | Fit two spectral peaks in a measured graphene sample. [Raman peak fitting](index/sources/raman-fitting.json) | Experimental design, uncertainty estimation, and reproducing scientific results from raw measurements. |
| Agentic workflows | 1 / 1 | Reconcile three calendar files and produce a meeting invitation under fixed constraints. [Scheduling under constraints](index/sources/constraints-scheduling.json) | Interacting with live services, recovering from tool failures, and completing workflows that require handoffs or approvals. |

Use perspectives to select across sources or families. For example, `debugging` selects checkout incident diagnosis and the Oracle monitoring gate. The tags and task metadata are recorded in the release manifests. [Selection commands](README.md#select-tasks)

## Detailed engineering categories

Links in the category lists point to pinned source metadata for indexed tasks.

### Backend

1. [API contracts and backward compatibility](index/sources/api-pagination.json)
2. Schema migrations and backfills
3. SQL correctness and performance
4. Background jobs and idempotency
5. Transactions and concurrency
6. Dependency failures and resilience
7. Authorization and tenant boundaries
8. Caching and invalidation

Repo patches with regression tests are the starting format. [SWE-bench](https://github.com/SWE-bench/SWE-bench) · [Terminal-Bench 2](https://github.com/harbor-framework/terminal-bench-2)

### DevOps

9. [Incident diagnosis and recovery](index/sources/checkout-incident.json)
10. CI workflows and release gates
11. Deployment and rollback
12. Infrastructure as code
13. Observability and SLOs
14. Build and dependency reproducibility
15. Backup and restore
16. Resource sizing and cost

Use recorded telemetry and configurations for verifiable operational decisions. [ITBench](https://github.com/itbench-hub/ITBench) · [AIOpsLab](https://github.com/microsoft/AIOpsLab)

### Machine learning

17. [Data contracts and quality](index/sources/training-data-quality.json)
18. [Feature engineering and training-serving parity](index/sources/feature-parity.json)
19. Training and reproducibility
20. Offline evaluation and model selection
21. [Model serving and inference](index/sources/serving.json)
22. [Model release and rollback decisions](index/sources/release-verification.json)
23. [Drift and monitoring](index/sources/monitoring-regression.json)

Check model behavior and the data, artifacts, and decisions around it. [Oracle MLOps-Bench](https://github.com/oracle-samples/mlops-bench) · [MLE-Bench](https://github.com/openai/mle-bench)

### Networking

24. [Segmentation and network policy](index/sources/network-segmentation.json)
25. Routing and reachability
26. DNS and service discovery
27. Ingress and load balancing
28. Addressing and subnet allocation
29. TLS and certificate configuration
30. Network troubleshooting

Use fictional topologies and configuration snapshots to check intended behavior and preserved flows. [NetConfEval](https://github.com/RedHatResearch/conext24-NetConfEval) · [Batfish](https://github.com/batfish/batfish)
