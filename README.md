# Harness Lab

Benchmark-driven agent setups across harnesses.

Harness Lab installs a versioned agent setup in your project and measures proposed additions so you can decide what belongs in your default setup.

## Features

- Install shared engineering guidance and four advisory reviewer roles while preserving existing project instructions.
- Compare the pinned setup with the same setup plus one candidate skill. Fresh workspaces and profiles keep unrelated user skills out of each trial.
- Review correctness, wall time, and reported token use. Use a saved measured setup as the baseline for your next comparison.

## Installation

```sh
curl -fsSL https://raw.githubusercontent.com/tseste/harness-lab/main/install.sh | sh
```

The installer uses `uv tool install` and obtains uv and Python when needed. It resolves the latest stable GitHub release to an exact commit and uses `main` when there’s no release.

To pin an installation, pass a tag in `vX.Y.Z` form or a full commit hash.

```sh
curl -fsSL https://raw.githubusercontent.com/tseste/harness-lab/main/install.sh | sh -s -- vX.Y.Z
```

## Usage

### Apply a setup

Install your harness separately, then run `setup` from the project you want to configure.

```sh
harness-lab setup codex
```

Use `--project PATH` to target another directory. Harness Lab records installed file hashes in `.harness-lab/setup.json`. [Setup definitions and harness instructions](setups/README.md)

### Evaluate a candidate skill

Codex evaluations require Linux, `bubblewrap`, and a Responses-compatible model endpoint. Put the candidate skill in a directory containing `SKILL.md`. This example uses the OpenAI API and assumes `OPENAI_API_KEY` is set.

```sh
export HARNESS_LAB_INFERENCE_URL=https://api.openai.com/v1
export HARNESS_LAB_INFERENCE_API_KEY="$OPENAI_API_KEY"
harness-lab eval --harness codex --task serving --skill ./candidate \
  --repeats 3 --model YOUR_EXACT_MODEL_ID
```

The runner grades each workspace after the agent stops. It scores the requested behavior and checks that existing behavior is preserved. Open the printed `report.md` for the comparison and `report.json` for the measurements. [Benchmark tasks, saved baselines, and local models](benchmarks/README.md)

## Supported harnesses

| Harness | Setup argument | Evaluations |
| --- | --- | --- |
| Codex | `codex` | Supported |
| Claude Code | `claude-code` | — |
| OpenCode | `opencode` | — |
| Hermes | `hermes` | — |

## Repository layout

- [`setups/`](setups/) holds setup manifests, shared guidance, and harness definitions.
- [`benchmarks/`](benchmarks/) holds task fixtures and verifiers, including the pinned Oracle serving task.
- [`research/`](research/) holds measured reports and their recorded results.

## Research

The first pilot compared the default Codex setup with and without `verification-methodology` on an ML release-evidence task. None of the six attempts completed the task, so the report recommends keeping the baseline. [Read the benchmark report](research/2026-12-08-verification-methodology/README.md)

## Development

Run the validator, tests, and package build with uv.

```sh
uv run --locked --extra eval python scripts/validate.py
uv run --locked --extra eval python -m unittest discover -s tests
uv build
```
