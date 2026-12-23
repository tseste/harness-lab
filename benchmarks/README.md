# Benchmarks

Use a benchmark to measure your agent setup or decide whether to adopt a change. For comparisons, run the same problems on the same harness and model with both setups. Check correctness first, then compare time and token use across comparable attempts.

## Select tasks

The Engineering Index pins the tasks in each release and records their upstream identity, family, runtime, grader, and content hash. A perspective is a tag that can select tasks from several sources.

| Selector | Selection |
| --- | --- |
| `--benchmark harness-lab` | All five tasks in the [Harness Lab release](index/harness-lab.json) |
| `--benchmark mlops-bench` | Three gates from a pinned [Oracle MLOps-Bench subset](index/mlops-bench.json) |
| `--benchmark terminal-bench-2` | Three tasks from an adapted, pinned [Terminal-Bench 2.0 subset](index/terminal-bench-2.json) |
| `--perspective debugging` | Debugging tasks from all registered releases |
| `--perspective ml,debugging` | Tasks carrying both tags. Combine with `--benchmark` to filter within a release. |
| `--task release-verification` | One registered problem. Use a directory such as `--task ./my-task` for a local task. |
| `--task implement --perspective ml` | The original curated suite of three Oracle MLOps-Bench gates |

Run a preview with `--harness codex` to see the JSON plan without a model, Codex sign-in, or inference. Unset `HARNESS_LAB_INFERENCE_URL` to select more than one problem.

```sh
harness-lab eval --harness codex --benchmark terminal-bench-2 --dry-run
harness-lab eval --harness codex --perspective ml,debugging --repeats 2 --dry-run
```

The plan lists task IDs, exclusions, subset status, arms, repeat count, distinct families, and total attempts. Unknown selectors and empty selections fail. Each selected task counts once per repeat and arm, even if it matches several tags. [Coverage and gaps](categories.md)

## Individual problems

| Problem | Use it to test whether the agent can | `--task` value |
| --- | --- | --- |
| [API pagination](api-pagination/prompt.md) | Add cursor pagination while preserving the existing catalog response and filters | `api-pagination` |
| [Checkout incident diagnosis](checkout-incident/prompt.md) | Identify the cause of checkout timeouts, cite the matching traces, and select a recovery action | `checkout-incident` |
| [Training data quality](training-data-quality/prompt.md) | Find invalid features and labels, mismatched schema versions, and overlap between training and holdout entities | `training-data-quality` |
| [Network segmentation](network-segmentation/prompt.md) | Apply a narrow policy change and preserve every other flow decision | `network-segmentation` |
| [Oracle serving gate](serving/) | Accept healthy request windows and flag excessive p95 latency, 5xx error rates, or stale telemetry in a release report | `serving` |
| [Oracle feature parity gate](feature-parity/) | Check for skew between offline and online feature values and flag stale records | `feature-parity` |
| [Oracle monitoring gate](monitoring-regression/) | Flag excessive alert rates and metric drift against a baseline | `monitoring-regression` |
| [ML release verification](release-verification/) | Reconcile model release evidence, identify the mismatched artifact, and write a verdict while preserving the original files | `release-verification` |
| [Log regex](regex-log/prompt.md) | Extract the last valid date from each log line that contains a valid IPv4 address | `regex-log` |
| [Raman peak fitting](raman-fitting/prompt.md) | Fit the G and 2D peaks in a measured graphene spectrum | `raman-fitting` |
| [Scheduling under constraints](constraints-scheduling/prompt.md) | Produce a valid calendar invitation from three calendars and a set of availability constraints | `constraints-scheduling` |

### Grading and scope

Harness Lab's own tasks check new behavior (F2P) and preserved behavior (P2P). The Oracle tasks report upstream F2P and P2P scores separately from local checks of the release decisions. The imported Terminal-Bench tasks use the upstream assertions and binary pass-all scoring in a workspace-relative, data-only verifier. Completion requires all applicable checks to pass.

API pagination and the three Oracle tasks execute submitted code and require Linux with bubblewrap for grading. The other tasks grade artifacts. When a perspective mixes sources, the report shows completion counts by source and keeps their check scores separate. Filtered runs and partial imports are labeled as subsets. Use their results for the selected tasks and families. [Coverage and gaps](categories.md)

## Run an evaluation

Skill discovery shows whether the configured skill was available to the agent. Reports mark invocation as unknown. Comparisons are exploratory and omit deltas when isolation is unverified or when duplicate names, missing candidate skills, or identical skill exposure prevent a distinct change from being verified.

### Native Codex

Sign in with `codex login` and run the benchmark from the project you want to measure. Suites use native Codex. If you have configured the isolated endpoint runner, unset `HARNESS_LAB_INFERENCE_URL` first. Omit the change to measure just your current setup.

```sh
harness-lab eval --harness codex --task release-verification --repeats 3 \
  --model YOUR_MODEL_ID --reasoning-effort low --timeout-seconds 300
```

Supply a skill to compare the current setup with the proposed change.

```sh
harness-lab eval --harness codex --task release-verification \
  --change skill ./verification-methodology --repeats 3 \
  --model YOUR_MODEL_ID --reasoning-effort low --timeout-seconds 300
```

`--profile everyday` is the native default. It freezes selected user and project configuration, instructions, and skills for the run. `--profile clean` keeps native authentication and starts without user or project context. Both profiles start each attempt with fresh task files. The runner adds the supplied skill only to candidate attempts and alternates arm order. Use `--agent-version` to require an exact CLI version.

Linux with bubblewrap provides verified native filesystem isolation. Native trials retain network access. Without bubblewrap, native runs are exploratory because Codex can still access host files beyond the copied context.

`--repeats` applies to each problem in each arm. The baseline example runs three attempts. The comparison runs three baseline and three candidate attempts. With `--task implement --perspective ml`, a comparison with three repeats runs 18 attempts and produces one report. A correctness regression on any problem leads to a recommendation to keep the baseline when every problem has comparable results.

Use `--change instructions ./candidate.md` to test a complete replacement for the Git project root’s `AGENTS.md`. This requires the everyday profile and Linux with bubblewrap. The report includes the unified diff and the observed instruction text match. `--skill DIR` remains a shortcut for `--change skill DIR`.

The runner prints the paths to the Markdown report and the JSON attempt records. The Markdown report goes in the current directory or at the file passed to `--output`. The records are saved beside it as `<report>.attempts.json`, with a unique filename if that path already exists. The report includes per-attempt results, usage, and the startup context that the installed Codex CLI exposes. Codex versions vary in the diagnostics they provide. Data-only grading uses the trusted task verifier. Tasks that execute submitted code require Linux and bubblewrap.

For Claude Code, OpenCode, and Hermes, use the [manual subscription walkthrough](subscriptions.md).

### Isolated Codex endpoint runner

Set `HARNESS_LAB_INFERENCE_URL` to measure a single problem through this backend. It uses the Codex CLI on Linux, bubblewrap, and a Responses-compatible endpoint.

The endpoint runner supports only `--profile clean`, its default. Run without a change to measure the pinned setup that `harness-lab setup codex` installs. From a checkout, prefix CLI commands with `uv run --extra eval`.

```bash
export HARNESS_LAB_INFERENCE_URL=https://api.openai.com/v1
export HARNESS_LAB_INFERENCE_API_KEY=...
harness-lab eval --harness codex --task serving \
  --repeats 3 --model YOUR_EXACT_MODEL_ID
```

Supply a skill to compare the baseline with a candidate that adds that skill.

```bash
harness-lab eval --harness codex --task serving --skill ./candidate \
  --repeats 3 --model YOUR_EXACT_MODEL_ID
```

The candidate directory needs a `SKILL.md` with normal Codex skill metadata. A loopback HTTP endpoint works for a local model. Use `--model-fingerprint` to record a `sha256:...` digest or immutable provider revision.

Each trial starts with the same frozen task files and an empty profile. Trials run with the primary Codex agent and delegation disabled. The verifier and reference answer stay outside the solving sandbox, and credentials stay in the host inference relay.

The serving grader calls the submitted API in a separate sandbox that keeps the tests and results outside the submission’s reach.

Open `report.md` and `report.json` in the printed run directory for task completion, new behavior (F2P), preserved behavior (P2P), median time, and reported usage. A baseline run reports one setup. A comparison reports both setups and their differences when the results are comparable. The runner grades timed-out workspaces after execution stops and counts them as incomplete. It records infrastructure failures separately and marks missing telemetry `N/A`.

A submission that fails to import fails its declared checks. API exceptions fail the affected checks. Verifier collection and sandbox startup errors count as infrastructure failures.

## Extend a measured setup

The isolated endpoint runner can reuse compatible results with `--baseline`. Supply the new skill with `--change skill` or `--skill` and pass the saved run's `baseline/` directory to reuse a baseline measurement.

```bash
harness-lab eval --harness codex --task serving --skill ./next-candidate \
  --baseline .evals/runs/eval-EXAMPLE/baseline \
  --repeats 3 --model YOUR_EXACT_MODEL_ID
```

Pass the `candidate/` directory or the comparison directory itself to build on a previous candidate. The next candidate preserves the saved release and skills, then adds the new skill. Reuse requires matching task inputs, harness version, model and backend identity, execution driver, and grader. `--agent-version` pins the expected Codex version. `--grader-python` selects an interpreter with `pytest==9.1.0`.

## Add your own task

Pick a real workflow you want the agent to handle better. Use the smallest fixture that represents the behavior you care about. For example, give the agent two versions of an ML release manifest, ask it to flag the changed schema, and grade the verdict against a known answer.

```text
my-task/
  prompt.md
  workspace/
  verifier/
    test_f2p.py
    test_p2p.py
```

1. Write the task and expected output in `prompt.md`. Put the starting files the agent needs in `workspace/`.
2. Add at least one Pytest check in each verifier. F2P checks the behavior or artifact the agent must produce. P2P checks behavior or input data the agent must preserve. Keep test cases and reference answers outside `workspace/`.
3. Check both groups against the starter and a known-good result. The starter should fail F2P and pass P2P. The reference should pass both.
4. Pass `--task ./my-task` to the [automated command above](#native-codex) without `--perspective`, or use the same prompt and starter files in the subscription walkthrough. A folder path works without registering the problem in Harness Lab.

The automated runner passes `prompt.md` to the harness and exposes `workspace/` to the agent. It runs the verifier after each trial. Code verifiers run in a network-disabled sandbox. [Example task layout](release-verification/)

Tasks can add `grading.json` to select a grading mode. The selection is recorded in task inputs and must match when reusing measured results.

| `mode` | Contract |
| --- | --- |
| `pytest` (default when absent) | The trusted verifier can import submitted modules and write to the workspace, preserving compatibility with existing Python tasks. Imported submissions share pytest's interpreter and can affect assertions or reports. Use this mode when that code is trusted. It does not isolate hostile code from scoring. Trusted verifier support files and parametrized tests remain supported. |
| `data-only` | For trusted verifiers that read artifacts, as in release verification. The workspace is absent from Python's import path. The verifier must avoid loading or executing workspace code. |
| `serving-rpc-v1`, `feature-parity-rpc-v1`, `monitoring-rpc-v1` | Adapters for the shipped Oracle problems' public APIs. The tests exchange JSON and artifacts with submitted code running in a separate application sandbox. |

For example, the release-verification task declares `{"mode": "data-only"}`. A data-only task can declare `{"mode": "data-only", "groups": ["f2p"]}` to preserve an upstream pass-all grader with no separate P2P score. New code tasks can use their own application adapter to separate submitted code from score generation.

### Register a release

Add a manifest under `benchmarks/index/` with the source revision, coverage, scoring, and pinned inventory digest for each task. Preserve upstream IDs, splits, and scoring where available. Record fixture and runtime adaptations alongside each task. Assign perspective tags for useful selections across releases. [Manifest examples](index/) · [Registry format](../src/harness_lab/index.py)

To distribute a new task with the CLI, include its directory in the source distribution and wheel configuration. Bundle inputs and license notices where redistribution permits. Record pinned acquisition instructions for inputs that require separate access. [Package configuration](../pyproject.toml)

To reproduce the adapted Terminal-Bench 2.0 subset, run `python scripts/import_terminal_bench_2.py <local-clone> --check` from the Harness Lab repository root. Supply the path to a local upstream clone containing the pinned revision. The check compares generated bytes without writing files. [Terminal-Bench 2.0 manifest](index/terminal-bench-2.json) · [Upstream source](https://github.com/harbor-framework/terminal-bench-2)

## Extend to another harness

The intended design is one shared runner with a native adapter per harness. The harness owns sign-in, model selection, and inference. Harness Lab owns trial preparation, grading, and reporting.

The parser and preflight select the Codex backend, and the native runner handles Codex execution and configuration observations. Keep task loading, suite selection, and grading shared when adding a harness. [CLI and grading](../src/harness_lab/evaluation.py) · [Native runner](../src/harness_lab/native.py)

1. Use the harness's supported CLI and native sign-in. Resolve and record its version and model before the run. Keep provider-specific configuration in the adapter.
2. Accept a prepared workspace, prompt, and timeout. Start a fresh session with the existing harness profile and project context. Keep verifier inputs outside the trial workspace.
3. Return completion, timeout, or execution failure, along with wall time, token use, and configuration observations when exposed. Let the shared grader decide correctness from the workspace.
4. Verify that the declared change is applied only to the candidate arm and that configuration observations, failures, and timeouts reach the report. Start with a controlled test, then run a native sign-in trial. [Tests](../tests/)

Setup definitions already exist for Codex, Claude Code, OpenCode, and Hermes. To change the files `harness-lab setup` installs, edit the relevant manifest and regenerate the pins. [Setup guide](../setups/README.md)
