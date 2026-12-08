# Measure a candidate before adopting it

Install Harness Lab with its eval dependencies and install the Codex CLI. The measured backend requires Linux, bubblewrap with working user/PID/network namespaces, and a Responses-compatible model endpoint. Other harnesses can use `harness-lab setup`; measured execution currently supports Codex only. It fails closed when isolation is unavailable.

```bash
pip install '.[eval]'
export HARNESS_LAB_INFERENCE_URL=https://api.openai.com/v1
export HARNESS_LAB_INFERENCE_API_KEY=...
harness-lab eval --harness codex --task serving --skill ./candidate \
  --repeats 3 --model YOUR_EXACT_MODEL_ID
```

The candidate directory must contain `SKILL.md` with the harness's normal skill metadata. A loopback HTTP endpoint is also supported for a local model. `--model-fingerprint sha256:...` records a trusted model artifact digest; an immutable provider revision can be supplied instead. The provider key stays in the host inference relay. The agent receives neither credentials nor direct host network access.

The default baseline is the exact published setup applied by `harness-lab setup`, not a bare agent. It installs the four reviewer role definitions. Measurements run with the primary Codex agent; delegation is disabled in this backend. Every trial starts from the same frozen task files, with a new workspace and empty profile. The candidate arm adds only the declared skill to that setup. Host home settings, unrelated skills, and prior conversations are absent. The verifier and reference answer are outside the solving sandbox. Frozen inputs, hashes, native event traces, final workspaces, usage, and verifier logs are retained under `.evals/runs/eval-*/`.

Open the printed `report.md` and `report.json`. They report task completion, F2P/P2P correctness, median agent and total time, tokens, and cost when available. Time and token results apply to the actual endpoint, model, and runtime recorded for the study. Timed-out workspaces are graded after the sandbox stops; timeout trials still count as incomplete. Infrastructure failures are explicit, and missing telemetry is `N/A`. JSON preserves numeric precision. A task-level pilot is evidence about that task, not a general capability claim. Review the traces to determine whether the candidate was actually read or invoked.

To extend any measured setup, pass its arm directory or a comparison directory. A comparison selects its candidate arm. The new arm preserves that setup's exact published release and previously declared skills, then adds the new skill.

```bash
harness-lab eval --harness codex --task serving --skill ./next-candidate \
  --baseline .evals/runs/eval-EXAMPLE/candidate \
  --repeats 3 --model YOUR_EXACT_MODEL_ID
```

Reuse verifies the frozen setup bytes, task/verifier inputs, installed Codex version, model/endpoint identity, execution driver, and grader configuration. It rejects missing or changed provenance and incomplete infrastructure runs. Old prototype runs without a frozen setup overlay remain evidence but cannot silently become a baseline. `--agent-version` can require a particular installed Codex release. `--grader-python` can select an interpreter with the pinned `pytest==9.1.0` installation.

For an ad hoc task, pass a directory to `--task` with this layout:

```text
my-task/
  prompt.md
  workspace/             # only these initial task files enter the solving sandbox
  verifier/
    test_f2p.py           # desired new behavior
    test_p2p.py           # behavior to preserve
```

Each verifier must collect at least one test. Tests run separately in a fresh network namespace, after solving has stopped. For the built-in serving task, the original Oracle problem, workspace, tests, reference, license, upstream revision and file hashes are in [`benchmarks/serving`](../benchmarks/serving). The reference is used only for verifier smoke checks and is never mounted into a solving trial.
