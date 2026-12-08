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

Run a manual comparison with the harness you already use. Apply the same setup to two fresh copies of the benchmark workspace, then add the candidate skill to one copy. Sign in through the harness and start a fresh session from each workspace.

| Harness | Sign in with a subscription | Start a session |
| --- | --- | --- |
| Codex | Run `codex login` and choose **Sign in with ChatGPT** | `codex` |
| Claude Code | Run `claude auth login` and sign in to your Claude account | `claude` |
| OpenCode | Open `opencode --standalone`, run `/connect`, and choose **Sign in with ChatGPT** under OpenAI or connect your OpenCode Go account | `opencode --standalone` |
| Hermes | Run `hermes model` and select **ChatGPT or Codex Subscription** | `hermes` |

Submit the same prompt with the same model and settings in both sessions. Use the supplied verifier to compare correctness and record elapsed time and token use when available. [Run a subscription comparison](benchmarks/subscriptions.md)

## Supported harnesses

| Harness | Setup argument | Automated `harness-lab eval` |
| --- | --- | --- |
| Codex | `codex` | Supported |
| Claude Code | `claude-code` | — |
| OpenCode | `opencode` | — |
| Hermes | `hermes` | — |

The current automated Codex backend uses a Responses-compatible endpoint. [Supported tasks and extension guide](benchmarks/README.md)

## Repository layout

- [`setups/`](setups/) holds setup manifests, shared guidance, and harness definitions.
- [`benchmarks/`](benchmarks/README.md) documents the tasks, how to add one, and how to extend the runner to another harness.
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
