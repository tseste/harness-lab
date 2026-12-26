# Benchmarks

Use a benchmark to measure your harness configuration or gather evidence about a proposed change. For comparisons, run the same problems on the same harness and model in both arms. Check correctness first, then compare time and token use across comparable attempts.

Run `harness-lab setup codex` to validate the bundled registry, create the cache directory, and check local prerequisites. This optional preparation command leaves the project untouched. Evaluations use the selected profile and the changes you supply.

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

Use `--dry-run` to preview the JSON plan without downloading tasks, signing into a harness, or calling a model. Unset `HARNESS_LAB_INFERENCE_URL` for evaluations that run more than one problem.

```sh
harness-lab eval --harness codex --benchmark terminal-bench-2 --dry-run
harness-lab eval --harness codex --perspective ml,debugging --repeats 2 --dry-run
```

The plan lists task IDs, exclusions, subset status, arms, repeat count, distinct families, and total attempts. Unknown selectors and empty selections fail. Each selected task counts once per repeat and arm, even if it matches several tags. [Coverage and gaps](categories.md)

### Cache benchmark tasks

The package includes the index and source metadata. When you select an indexed task for evaluation, Harness Lab downloads its pinned inputs on first use, verifies their hashes, and caches the prepared task after checking its inventory against the index.

Use `--fetch-only` to prepare tasks before running an evaluation. This requires neither harness sign-in nor a model. The command prints each task ID and its cache path, separated by a tab.

```sh
harness-lab eval --harness codex --benchmark harness-lab --fetch-only
```

Set `HARNESS_LAB_CACHE` to an absolute path to choose the cache directory. The default is `$XDG_CACHE_HOME/harness-lab` when `XDG_CACHE_HOME` is an absolute path, or `~/.cache/harness-lab` otherwise. Set `HARNESS_LAB_OFFLINE=1` to allow only already cached benchmark inputs. Inference still follows the selected backend's network settings.

## Individual problems

| Problem | Use it to test whether the agent can | `--task` value |
| --- | --- | --- |
| [API pagination](index/sources/api-pagination.json) | Add cursor pagination while preserving the existing catalog response and filters | `api-pagination` |
| [Checkout incident diagnosis](index/sources/checkout-incident.json) | Identify the cause of checkout timeouts, cite the matching traces, and select a recovery action | `checkout-incident` |
| [Training data quality](index/sources/training-data-quality.json) | Find invalid features and labels, mismatched schema versions, and overlap between training and holdout entities | `training-data-quality` |
| [Network segmentation](index/sources/network-segmentation.json) | Apply a narrow policy change and preserve every other flow decision | `network-segmentation` |
| [Oracle serving gate](index/sources/serving.json) | Accept healthy request windows and flag excessive p95 latency, 5xx error rates, or stale telemetry in a release report | `serving` |
| [Oracle feature parity gate](index/sources/feature-parity.json) | Check for skew between offline and online feature values and flag stale records | `feature-parity` |
| [Oracle monitoring gate](index/sources/monitoring-regression.json) | Flag excessive alert rates and metric drift against a baseline | `monitoring-regression` |
| [ML release verification](index/sources/release-verification.json) | Reconcile model release evidence, identify the mismatched artifact, and write a verdict while preserving the original files | `release-verification` |
| [Log regex](index/sources/regex-log.json) | Extract the last valid date from each log line that contains a valid IPv4 address | `regex-log` |
| [Raman peak fitting](index/sources/raman-fitting.json) | Fit the G and 2D peaks in a measured graphene spectrum | `raman-fitting` |
| [Scheduling under constraints](index/sources/constraints-scheduling.json) | Produce a valid calendar invitation from three calendars and a set of availability constraints | `constraints-scheduling` |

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

`--profile everyday` is the native default. It freezes selected user and project configuration, instructions, and skills for the run, including any build already present in that context. `--profile clean` keeps native authentication and starts from the task workspace without an installed build or your user or project context. Both profiles start each attempt with fresh task files. The runner adds the supplied skill only to candidate attempts and alternates arm order. Use `--agent-version` to require an exact CLI version.

Everyday user profile symlinks must resolve to specific inputs within `HOME` or `CODEX_HOME`. The runner rejects hard links and symlinks to credentials, private state, benchmark data, diagnostic evidence, or broad directories. Project context must use regular files and directories without symlinks. Attempts use a restricted `PATH` and environment. The report warns when configured hooks or MCP commands may depend on host files or tools that the attempt cannot access. Use `--profile clean` to omit the everyday inputs.

Linux with bubblewrap provides verified native filesystem isolation. Native trials retain network access. Without bubblewrap, native runs are exploratory because Codex can still access host files beyond the copied context.

`--repeats` applies to each problem in each arm. The baseline example runs three attempts. The comparison runs three baseline and three candidate attempts. With `--task implement --perspective ml`, a comparison with three repeats runs 18 attempts and produces one report.

Repeat IDs establish coverage. The report compares total completions and passed checks per task across repeats. Swapping the order of identical results leaves correctness unchanged. If every failed check has a distinct recorded ID within its attempt, the report also compares individual checks. One task can improve on one check and regress on another.

When only some tasks qualify, the report keeps their comparisons in `measurement.task_pairs` and leaves `measurement.paired` null. All attempts still count in the arm summaries. Differences in measured correctness are inconclusive without a statistical protocol. The experiment owner decides whether to adopt a change.

Use `--change instructions ./candidate.md` to test a complete replacement for the Git project root’s `AGENTS.md`. This requires the everyday profile and Linux with bubblewrap. The report includes the unified diff and the observed instruction text match. `--skill DIR` remains a shortcut for `--change skill DIR`.

The runner prints the paths to the Markdown report and the JSON attempt records. The Markdown report goes in the current directory or at the file passed to `--output`. The records are saved beside it as `<report>.attempts.json`, with a unique filename if that path already exists. The report includes per-attempt results, usage, and the startup context that the installed Codex CLI exposes. Codex versions vary in the diagnostics they provide. Data-only grading uses the trusted task verifier. Tasks that execute submitted code require Linux and bubblewrap.

When a native attempt fails or times out, available raw diagnostics are saved under `~/.local/state/harness-lab/evidence/<run>/<attempt>/`. The attempt records include a relative reference when evidence was saved. The runner creates private directories and files with owner-only permissions and warns when it cannot save some evidence. These permissions limit access by other ordinary user accounts. Processes running as the same user and privileged users can still read the diagnostics.

### Native OpenCode

Install OpenCode and connect the provider using its normal sign-in. Use `opencode models` to find the exact model ID. Unset `HARNESS_LAB_INFERENCE_URL` before running a measured attempt.

```sh
harness-lab eval --harness opencode --task release-verification --repeats 3 \
  --model PROVIDER/MODEL
```

Pass `--variant NAME` to select an OpenCode model variant, or omit it to use the provider's default. OpenCode uses the same task selection, grading, and reporting as native Codex. Artifact grading works without bubblewrap as an exploratory measurement. Executable-code grading and verified native filesystem isolation require Linux with bubblewrap.

The `everyday` profile freezes supported user and project context. It includes OpenCode configuration, skills, local agents, commands, modes, plugins, and tools, plus shared `AGENTS.md` and skill paths. It uses the OpenCode user config and data directories under `XDG_CONFIG_HOME` and `XDG_DATA_HOME`, or their standard home-directory defaults. Attempts copy the selected provider's entry from OpenCode's authentication file and inherit supported provider API keys and proxy variables. Native provider configuration in standard OpenCode files works in everyday runs. Environment-injected OpenCode configuration, arbitrary environment variables, and external credential stores are outside the frozen context. Use `--profile clean` for fresh task files and native authentication without the everyday configuration.

Use `--change skill DIR` to place a supplied skill under `.agents/skills` in candidate workspaces. Use `--change instructions FILE` with the everyday profile and bubblewrap to replace the Git project root's `AGENTS.md` in candidate attempts. OpenCode can list discovered skills, but its CLI leaves rendered model exposure unverified. Both comparisons report each arm's measurements and qualify conclusions as exploratory.

Usage and completed steps come from OpenCode's JSONL stream for the primary session. Nested sessions can have additional usage. Missing or incomplete telemetry remains unknown. Positive cost values are OpenCode's model price estimates.

For Claude Code and Hermes, use the [manual subscription walkthrough](subscriptions.md).

### Isolated Codex endpoint runner

Set `HARNESS_LAB_INFERENCE_URL` to measure a single problem through this backend. It uses the Codex CLI on Linux, bubblewrap, and a Responses-compatible endpoint.

The endpoint runner uses `--profile clean`. A fresh baseline starts from the task workspace and an empty profile without an installed build. From a checkout, prefix CLI commands with `uv run --locked --extra eval`.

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

Each trial starts with the same frozen task files and an empty profile. Candidate trials include the supplied skill. Trials run with the primary Codex agent and delegation disabled. The verifier and reference answer stay outside the solving sandbox, and credentials stay in the host inference relay.

The serving grader calls the submitted API in a separate sandbox that keeps the tests and results outside the submission’s reach.

Open `report.md` and `report.json` in the printed run directory for task completion, new behavior (F2P), preserved behavior (P2P), and the shared measurements below. A baseline run reports one setup. A comparison reports both setups and their differences when the results are comparable. The runner grades timed-out workspaces after execution stops and counts them as incomplete. It records infrastructure failures separately.

A submission that fails to import fails its declared checks. API exceptions fail the affected checks. Verifier collection and sandbox startup errors count as infrastructure failures.

### Read the measurements

- **Workspace changes.** The final diff compares the prepared workspace with the workspace after execution and before grading. It excludes `.git` and edits that were reverted during the attempt. Binary changes count as changed files and contribute zero text lines. Unsafe or oversized snapshots make workspace change counts unavailable, and a diff that exceeds the line comparison limits can still report file counts.
- **Time and turns.** Compare agent wall time for execution and end-to-end time for the whole attempt. Reports show setup and grading times separately. Native Codex marks agent turns as unknown because its CLI turn events lack model-response boundaries. The endpoint relay counts distinct completed model responses when it observes complete response boundaries.
- **Coverage and spend.** The summary shows median, range, and measured attempts out of assigned attempts. A dash means unavailable. Paired differences for a metric require observations for both arms on every comparable pair in the group. Spend uses reported USD amounts only, and the report gives cost per verified completion only when every assigned attempt has reported spend and at least one passed.
- **Trace evidence.** The attempt records retain structured trace counts, digests, and references. New traces also keep up to 256 tool completions in order as `edit`, `test_passed`, `test_failed`, `test_unknown`, or `other`. These labels omit commands, arguments and file paths. Test labels reflect the exit status of recognized commands. Shell edits, wrappers and external checks may go unrecognized. Offline analysis excludes incomplete action sequences from behavioral findings. Keep the raw endpoint run directory private because workspaces and logs can contain task content. Review instruction replacement diffs before sharing a native report.

## Reuse a measured endpoint baseline

The isolated endpoint runner can reuse compatible results with `--baseline`. Supply the new skill with `--change skill` or `--skill` and pass the saved run's `baseline/` directory to reuse a baseline measurement.

```bash
harness-lab eval --harness codex --task serving --skill ./next-candidate \
  --baseline .evals/runs/eval-EXAMPLE/baseline \
  --repeats 3 --model YOUR_EXACT_MODEL_ID
```

Pass the `candidate/` directory or the comparison directory itself to use the previous candidate as the baseline. The new comparison keeps that arm's recorded context and adds the supplied skill only to the new candidate. Reuse requires matching task inputs, harness version, model and backend identity, execution driver, and grader. `--agent-version` pins the expected Codex version. `--grader-python` selects an interpreter with `pytest==9.1.0`.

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

The automated runner passes `prompt.md` to the harness and exposes `workspace/` to the agent. It runs the verifier after each trial. Code verifiers run in a network-disabled sandbox. [Example task layout](https://github.com/tseste/harness-lab/tree/0ccc35a8c51c69fa8af6da2ffeba8662c421b004/benchmarks/release-verification)

Tasks can add `grading.json` to select a grading mode. The selection is recorded in task inputs and must match when reusing measured results.

| `mode` | Contract |
| --- | --- |
| `pytest` (default when absent) | The trusted verifier can import submitted modules and write to the workspace, preserving compatibility with existing Python tasks. Imported submissions share pytest's interpreter and can affect assertions or reports. Use this mode when that code is trusted. It does not isolate hostile code from scoring. Trusted verifier support files and parametrized tests remain supported. |
| `data-only` | For trusted verifiers that read artifacts, as in release verification. The workspace is absent from Python's import path. The verifier must avoid loading or executing workspace code. |
| `serving-rpc-v1`, `feature-parity-rpc-v1`, `monitoring-rpc-v1` | Adapters for the indexed Oracle problems' public APIs. The tests exchange JSON and artifacts with submitted code running in a separate application sandbox. |

For example, the release-verification task declares `{"mode": "data-only"}`. A data-only task can declare `{"mode": "data-only", "groups": ["f2p"]}` to preserve an upstream pass-all grader with no separate P2P score. New code tasks can use their own application adapter to separate submitted code from score generation.

### Register a release

Add the release under `benchmarks/index/` with its source revision, adapter, coverage, scoring, and the prepared inventory digest for each task. Preserve upstream IDs, splits, and scoring where available. Assign perspective tags for selection across releases. [Manifest examples](index/) · [Registry format](../src/harness_lab/index.py)

For each indexed task, add `benchmarks/index/sources/<task-id>.json` with its pinned inputs, hashes, licensing, and upstream provenance. Add any necessary fixture or runtime adaptations in the adapter code, then check the prepared inventory with `--fetch-only` using an empty cache. [Source metadata examples](index/sources/) · [Task adapters](../src/harness_lab/adapters.py)

## Extend to another harness

The intended design is one shared runner with a native adapter per harness. The harness owns sign-in, model selection, and inference. Harness Lab owns trial preparation, grading, and reporting.

The parser and preflight select a backend. The native runner delegates execution and configuration observations to a host adapter. Keep task loading, suite selection, and grading shared when adding a harness. [CLI and grading](../src/harness_lab/evaluation.py) · [Native runner](../src/harness_lab/native.py)

1. Use the harness's supported CLI and native sign-in. Resolve and record its version and model before the run. Keep provider-specific configuration in the adapter.
2. Accept a prepared workspace, prompt, and timeout. Start a fresh session with the existing harness profile and project context. Keep verifier inputs outside the trial workspace.
3. Return completion, timeout, or execution failure, along with wall time, token use, and configuration observations when exposed. Let the shared grader decide correctness from the workspace.
4. Verify that the declared change is applied only to the candidate arm and that configuration observations, failures, and timeouts reach the report. Start with a controlled test, then run a native sign-in trial. [Tests](../tests/)

To change the optional staff engineer build installed by `harness-lab apply`, edit the role definitions or guidance and regenerate the manifests. [Build guide](../builds/staff-engineer/README.md#change-the-build)
