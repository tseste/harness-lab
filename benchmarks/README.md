# Benchmark a candidate skill

This guide covers automated `harness-lab eval` runs. For a comparison using your harness’s own sign-in, see the [subscription walkthrough](subscriptions.md).

Install Harness Lab and the Codex CLI. Measured execution currently supports Codex on Linux, with bubblewrap user/PID/network namespaces and a Responses-compatible endpoint.

From a checkout, prefix CLI commands with `uv run --extra eval`.

```bash
export HARNESS_LAB_INFERENCE_URL=https://api.openai.com/v1
export HARNESS_LAB_INFERENCE_API_KEY=...
harness-lab eval --harness codex --task serving --skill ./candidate \
  --repeats 3 --model YOUR_EXACT_MODEL_ID
```

The candidate directory needs a `SKILL.md` with normal Codex skill metadata. A loopback HTTP endpoint also works for a local model. Use `--model-fingerprint sha256:...` to record a trusted model digest or immutable provider revision.

The baseline uses the exact published setup, including its four reviewer definitions. The candidate arm adds the declared skill. Each trial starts from the same frozen task files with a fresh workspace and empty profile. Measurements use the primary Codex agent with delegation disabled. Unrelated home settings and skills are absent. The verifier and reference answer stay outside the solving sandbox. Provider credentials remain in the host inference relay.

Open the printed `report.md` and `report.json`. They show task completion, new behavior (F2P), preserved behavior (P2P), median time, tokens, and cost when available. Timed-out workspaces are graded after execution stops and still count as incomplete. Infrastructure failures are explicit. Missing telemetry is `N/A`. Traces, frozen inputs, hashes, workspaces, and verifier logs remain in `.evals/runs/`. Inspect traces for evidence that the agent used the skill. Results apply to the recorded task, model, endpoint, and runtime.

## Extend a measured setup

```bash
harness-lab eval --harness codex --task serving --skill ./next-candidate \
  --baseline .evals/runs/eval-EXAMPLE/candidate \
  --repeats 3 --model YOUR_EXACT_MODEL_ID
```

An arm directory selects that measured setup. A comparison directory selects its candidate arm. The next candidate preserves the saved release and declared skills, then adds the new skill. Reuse verifies setup bytes, task/verifier inputs, Codex version, model/endpoint identity, execution driver, and grader configuration. It rejects missing or changed provenance and infrastructure-incomplete runs. `--agent-version` can require an installed Codex release. `--grader-python` selects an interpreter with `pytest==9.1.0`.

## Tasks

- [`serving`](serving/) contains the pinned Oracle MLOps-Bench problem, starting workspace, tests, reference, license, and upstream hashes. Its verifier scores F2P and P2P separately.
- [`release-verification`](release-verification/) is the small, assistant-authored evidence-reconciliation task used in the [first measured pilot](../research/2026-12-08-verification-methodology/README.md).

To use another task, pass its directory to `--task`:

```text
my-task/
  prompt.md
  workspace/
  verifier/
    test_f2p.py
    test_p2p.py
```

Only `workspace/` enters the solving sandbox. Each verifier must collect at least one test. Verification runs without network access after solving stops.
