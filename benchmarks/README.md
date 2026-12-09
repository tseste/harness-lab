# Benchmarks

Use a benchmark to decide whether a candidate skill belongs in your default agent setup. Run the same task on the same harness and model with your current setup and with one skill added. Check correctness first, then compare time and token use across comparable attempts. [Example decision](../research/2026-12-08-verification-methodology/README.md)

## Supported tasks

| Task | Use it to test whether the agent can | `--task` value |
| --- | --- | --- |
| [API pagination](api-pagination/prompt.md) | Add cursor pagination while preserving the existing catalog response and filters | `api-pagination` |
| [Checkout incident diagnosis](checkout-incident/prompt.md) | Identify the cause of checkout timeouts, cite the matching traces, and select a recovery action | `checkout-incident` |
| [Training data quality](training-data-quality/prompt.md) | Find invalid features and labels, mismatched schema versions, and overlap between training and holdout entities | `training-data-quality` |
| [Network segmentation](network-segmentation/prompt.md) | Apply a narrow policy change and preserve every other flow decision | `network-segmentation` |
| [Oracle serving gate](serving/) | Implement an ML serving gate that writes the required report and catches missing fields, duplicates, and stale records | `serving` |
| [ML release verification](release-verification/) | Reconcile model release evidence, identify the mismatched artifact, and write a verdict while preserving the original files | `release-verification` |

These tasks ship with the CLI. API pagination and the Oracle serving gate execute submitted code and use Linux bubblewrap for grading. The other tasks grade data files. You can also pass a task directory such as `./benchmarks/release-verification` from a checkout. [Benchmark categories](categories.md) · [Manual subscription walkthrough](subscriptions.md)

## Run a comparison

### Native Codex

Sign in with `codex login` and run the comparison from the project you want to measure.

```sh
harness-lab eval --harness codex --task release-verification \
  --change skill ./verification-methodology --repeats 3 \
  --model YOUR_MODEL_ID --reasoning-effort low --timeout-seconds 300
```

The runner starts fresh Codex sessions in temporary task directories under your project. Codex loads your usual profile, project instructions, and permissions. The runner adds the skill only in candidate directories and alternates the order of baseline and candidate attempts. Use `--agent-version` to require an exact CLI version.

Use `--change instructions ./candidate.md` to test a complete replacement for the Git project root’s `AGENTS.md`. On Linux, bubblewrap presents a snapshot of the original file to baseline sessions and the replacement file to candidate sessions at the same path. The report includes the unified diff and the observed instruction text match. `--skill DIR` remains a shortcut for `--change skill DIR`.

The Markdown report goes in the current directory or at the file passed to `--output`. It includes per-attempt results, usage, and the startup context that the installed Codex CLI exposes. Codex versions vary in the diagnostics they provide. Data-only grading uses the trusted task verifier. Tasks that execute submitted code require Linux and bubblewrap.

For Claude Code, OpenCode, and Hermes, use the [manual subscription walkthrough](subscriptions.md).

### Isolated Codex endpoint runner

Set `HARNESS_LAB_INFERENCE_URL` to select this backend. It uses the Codex CLI on Linux, bubblewrap, and a Responses-compatible endpoint.

From a checkout, prefix CLI commands with `uv run --extra eval`.

```bash
export HARNESS_LAB_INFERENCE_URL=https://api.openai.com/v1
export HARNESS_LAB_INFERENCE_API_KEY=...
harness-lab eval --harness codex --task serving --skill ./candidate \
  --repeats 3 --model YOUR_EXACT_MODEL_ID
```

The candidate directory needs a `SKILL.md` with normal Codex skill metadata. A loopback HTTP endpoint works for a local model. Use `--model-fingerprint` to record a `sha256:...` digest or immutable provider revision.

The default baseline uses the same pinned setup as `harness-lab setup codex`. The candidate adds the declared skill. Each trial starts with the same frozen task files and an empty profile. Trials run with the primary Codex agent and delegation disabled. The verifier and reference answer stay outside the solving sandbox, and credentials stay in the host inference relay.

The serving verifier starts independently of workspace Python files and imports its declared pytest runtime before loading tests. Its frozen tests call a trusted API proxy. The submitted serving module runs in a second sandbox with separate process, filesystem, and network namespaces. That application receives JSON API inputs and exposes JSON results, current public constants, and emitted artifact bytes. It cannot access the tests or JUnit reports. Application state persists within each test group, including threshold defaults, and artifact paths retain the values requested by the frozen tests. Application import and API requests share the existing 120-second group budget. The host watchdog allows an additional 30 seconds for trusted startup and cleanup. The original Oracle fixtures and provenance remain unchanged.

Open the printed `report.md` and `report.json` for task completion, new behavior (F2P), preserved behavior (P2P), median time, and reported usage. The runner grades timed-out workspaces after execution stops and counts them as incomplete. It records infrastructure failures separately and marks missing telemetry `N/A`. Inspect traces in `.evals/runs/` for evidence that the agent used the skill.

A serving implementation that cannot import, including one with invalid syntax, fails the declared checks and remains in their F2P/P2P denominators. Ordinary API exceptions fail the affected checks. Trusted verifier collection faults and interpreter or sandbox launch failures remain infrastructure failures.

## Extend a measured setup

```bash
harness-lab eval --harness codex --task serving --skill ./next-candidate \
  --baseline .evals/runs/eval-EXAMPLE/candidate \
  --repeats 3 --model YOUR_EXACT_MODEL_ID
```

An arm directory selects that measured setup. A comparison directory selects its candidate arm. The next candidate preserves the saved release and skills, then adds the new skill. Reuse requires matching task inputs, harness version, model and backend identity, execution driver, and grader. `--agent-version` pins the expected Codex version. `--grader-python` selects an interpreter with `pytest==9.1.0`.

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
4. Pass `--task ./my-task` to the [automated command above](#automated-codex-runner), or use the same prompt and starter files in the subscription walkthrough. A folder path works without registering the task in Harness Lab.

The automated runner passes `prompt.md` to the harness and exposes `workspace/` to the agent. It runs the verifier after each trial. Code verifiers run in a network-disabled sandbox. [Example task layout](release-verification/)

Tasks can add `grading.json` to select a grading mode. The selection is recorded in task inputs and must match when reusing measured results.

| `mode` | Contract |
| --- | --- |
| `pytest` (default when absent) | The trusted verifier can import submitted modules and write to the workspace, preserving compatibility with existing Python tasks. Imported submissions share pytest's interpreter and can affect assertions or reports. Use this mode when that code is trusted. It does not isolate hostile code from scoring. Trusted verifier support files and parametrized tests remain supported. |
| `data-only` | For trusted verifiers that only read artifacts, as in release verification. The workspace is read-only and is absent from Python's import path. The verifier must not explicitly load or execute workspace code. |
| `serving-rpc-v1` | The shipped serving task's specific public API, with JSON inputs/results and artifacts beneath pytest's temporary directory. Submitted code executes in its own application sandbox. This adapter does not provide a general Python import interface. |

For example, the release-verification task declares `{"mode": "data-only"}`. Other code tasks need their own application adapter to obtain the serving task's separation between submitted code and score generation. The default mode preserves their existing import behavior.

## Extend to another harness

The intended design is one shared runner with a native adapter per harness. The harness owns sign-in, model selection, and inference. Harness Lab owns trial preparation, isolation, grading, and reporting. The target CLI keeps the same arguments across harnesses. For example, `harness-lab eval --harness claude-code --task serving --skill ./candidate --repeats 3` describes the intended workflow once that adapter exists.

Today the parser and preflight in [`evaluation.py`](../src/harness_lab/evaluation.py) select the Codex backend directly. The trial call in [`execution.py`](../src/harness_lab/execution.py) is the starting point for extracting an adapter boundary. Keep task loading and grading shared when adding a backend.

1. Use the harness's supported CLI and native sign-in. Resolve and record its version and model before the run. Keep provider-specific configuration in the adapter.
2. Accept a prepared workspace, prompt, fresh profile, output directory, and timeout. Keep login credentials separate from the agent's tool-visible files. Load only the declared trial configuration and keep verifiers outside the solving environment.
3. Return completion, timeout, or execution failure, along with wall time and usage when exposed. Save the native trace and keep unavailable metrics empty. Let the shared grader decide correctness from the workspace.
4. Verify that both arms differ only by the candidate, that personal skills and configuration stay out, and that failures and timeouts are reported. Start with a controlled test, then run a native sign-in trial to verify that the adapter works end to end. [Tests](../tests/)

Setup definitions already exist for Codex, Claude Code, OpenCode, and Hermes. To change the files `harness-lab setup` installs, edit the relevant manifest and regenerate the pins. [Setup guide](../setups/README.md)
