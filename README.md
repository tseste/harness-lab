# Harness Lab

As agent rules and skills accumulate, it gets harder to tell which additions earn their place. A skill can help on the task you added it for and break behavior your project already relies on.

Harness Lab installs versioned project setups for Codex, Claude Code, OpenCode, and Hermes. Compare one candidate skill against a pinned setup before you adopt it.

## Features

- **Keep shared guidance consistent.** `harness-lab setup` preserves existing project instructions and records the setup release and file hashes in `.harness-lab/setup.json`. The default evaluation baseline uses the same installation code.
- **Check for regressions.** Grade what the candidate is supposed to improve and what it needs to preserve. Automated Codex trials use fresh workspaces and profiles so unrelated user skills stay out of the comparison.
- **Build on a measured setup.** Review correctness, wall time, and reported token use before adopting a change. Use `--baseline` to carry a compatible saved setup into your next comparison. Maintainers decide which changes go into the published setup.

## Example report

The first pilot tested `verification-methodology` on an ML release-evidence task with Codex and local Qwen3 0.6B. It ran three attempts per arm.

| Metric | Baseline | With skill |
| --- | ---: | ---: |
| Task completions among scored trials | 0/2 | 0/3 |
| New-behavior checks passed | 0/4 | 0/6 |
| Preservation checks passed | 6/6 | 9/9 |
| Median end-to-end time | 59.66 s (2 trials) | 62.59 s (3 trials) |
| Median reported tokens | 10,419 (2 trials) | 16,270 (2 trials) |

One baseline attempt failed at the backend and one candidate attempt timed out. The report omitted efficiency deltas because coverage differed. The review recommended keeping the baseline because the candidate showed no correctness gain and the traces left skill use unconfirmed. [Read the pilot report](research/2026-12-08-verification-methodology/README.md)

## Installation

macOS and Linux:

```sh
curl -fsSL https://raw.githubusercontent.com/tseste/harness-lab/main/install.sh | sh
```

Windows PowerShell:

```powershell
irm https://raw.githubusercontent.com/tseste/harness-lab/main/install.ps1 | iex
```

Both installers use `uv tool install` with the evaluation extra, including pytest. They obtain uv and Python 3.11 or newer when needed. Each resolves the latest stable GitHub release to an exact commit and uses `main` when there’s no release.

If the tool bin directory is missing from `PATH`, follow uv's printed PATH instruction.

To pin an installation, pass a tag in `vX.Y.Z` form or a full commit hash.

```sh
curl -fsSL https://raw.githubusercontent.com/tseste/harness-lab/main/install.sh | sh -s -- vX.Y.Z
```

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/tseste/harness-lab/main/install.ps1))) -Revision vX.Y.Z
```

Installation and project setup run natively on Windows. Automated evaluation currently requires Linux and bubblewrap.

## Usage

### Apply a setup

Install your harness separately, then run `setup` from the project you want to configure.

```sh
harness-lab setup codex
```

Use `--project PATH` to target another directory. [Setup definitions and harness instructions](setups/README.md)

The setup includes four advisory reviewers you can call when you need a focused second opinion.

| Reviewer | Use it to |
| --- | --- |
| `staff-code-reviewer` | Review consequential code changes and their tests before integration |
| `staff-security-reviewer` | Check changed trust boundaries, access controls, or sensitive data flows |
| `ml-release-reviewer` | Assess release evidence, compatibility, and rollback for an ML change |
| `production-investigator` | Compare incident hypotheses and choose the next check |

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

The automated Codex backend uses bubblewrap on Linux and accepts hosted or local models through a Responses-compatible endpoint. Run a separate comparison for each model you want to test. [Supported tasks and extension guide](benchmarks/README.md)

## Repository layout

- [`setups/`](setups/) holds setup manifests, shared guidance, and harness definitions.
- [`benchmarks/`](benchmarks/README.md) documents the tasks, how to add one, and how to extend the runner to another harness.
- [`research/`](research/) holds measured reports and their recorded results.

## Development

Run the validator, tests, and package build with uv.

```sh
uv run --locked --extra eval python scripts/validate.py
uv run --locked --extra eval python -m unittest discover -s tests
uv build
```
