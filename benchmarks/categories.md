# Benchmark categories

The catalog covers backend development, DevOps, machine learning, and networking. Links mark the categories with a shipped task. A category can have implementation, diagnosis, and review tasks.

## Backend

1. [API contracts and backward compatibility](api-pagination/prompt.md)
2. Schema migrations and backfills
3. SQL correctness and performance
4. Background jobs and idempotency
5. Transactions and concurrency
6. Dependency failures and resilience
7. Authorization and tenant boundaries
8. Caching and invalidation

Repo patches with regression tests are the starting format. [SWE-bench](https://github.com/SWE-bench/SWE-bench) · [Terminal-Bench 2](https://github.com/harbor-framework/terminal-bench-2)

## DevOps

9. [Incident diagnosis and recovery](checkout-incident/prompt.md)
10. CI workflows and release gates
11. Deployment and rollback
12. Infrastructure as code
13. Observability and SLOs
14. Build and dependency reproducibility
15. Backup and restore
16. Resource sizing and cost

Use recorded telemetry and configurations for verifiable operational decisions. [ITBench](https://github.com/itbench-hub/ITBench) · [AIOpsLab](https://github.com/microsoft/AIOpsLab)

## Machine learning

17. [Data contracts and quality](training-data-quality/prompt.md)
18. [Feature engineering and training-serving parity](feature-parity/)
19. Training and reproducibility
20. Offline evaluation and model selection
21. [Model serving and inference](serving/)
22. [Model release and rollback decisions](release-verification/)
23. [Drift and monitoring](monitoring-regression/)

Check model behavior and the data, artifacts, and decisions around it. [Oracle MLOps-Bench](https://github.com/oracle-samples/mlops-bench) · [MLE-Bench](https://github.com/openai/mle-bench)

## Networking

24. [Segmentation and network policy](network-segmentation/prompt.md)
25. Routing and reachability
26. DNS and service discovery
27. Ingress and load balancing
28. Addressing and subnet allocation
29. TLS and certificate configuration
30. Network troubleshooting

Use fictional topologies and configuration snapshots to check intended behavior and preserved flows. [NetConfEval](https://github.com/RedHatResearch/conext24-NetConfEval) · [Batfish](https://github.com/batfish/batfish)
