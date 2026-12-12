# Harness Lab

As agent rules and skills accumulate, it gets harder to tell which additions earn their place. A skill can help on the task you added it for and break behavior your project already relies on.

Harness Lab installs versioned project setups for Codex, Claude Code, OpenCode, and Hermes. Compare your current Codex setup with the same setup plus a candidate skill before you adopt it.

## Features

- **Install versioned project guidance.** `harness-lab setup` adds the selected harness’s guidance and reviewers and records the release and file hashes in that harness’s `setup.json` receipt.
- **Check for regressions.** Grade what the candidate is supposed to improve and what it needs to preserve. Native Codex trials report the observed user and project context. The isolated endpoint runner uses fresh profiles.
- **Build on a measured setup.** Review correctness, wall time, and reported token use before adopting a change. The isolated endpoint runner can also compare against a compatible saved run.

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

Installation, project setup, and the Codex release-verification comparison run natively on Windows. The isolated endpoint runner and executable-code grader use Linux and bubblewrap.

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

Each harness installs and records its own guidance and reviewers. You can install multiple harnesses in one checkout and remove them independently.

### Remove a setup

Run `uninstall` from the configured project or pass `--project PATH`.

```sh
harness-lab uninstall codex
```

Uninstall uses the selected harness’s receipt to remove its unchanged installed files and guidance. It keeps existing files and reports files with local edits. For an older installation with the shared `.harness-lab/setup.json` receipt, follow the [legacy uninstall instructions](setups/README.md#previous-setups) before installing the current setup.

### Evaluate a setup change

Run `codex login` once and choose **Sign in with ChatGPT**. From the project whose setup you want to measure, run the comparison with a model your Codex account supports.

```sh
harness-lab eval --harness codex --task implement --perspective ml \
  --change skill ./verification-methodology --repeats 3 \
  --model YOUR_MODEL_ID --reasoning-effort low --timeout-seconds 300
```

Each attempt starts with fresh task files and your normal Codex profile and project context. The candidate attempts also load the specified skill. The Markdown report lists observed configuration, correctness, preservation, wall time, and available token counts. It goes in the current directory. Use `--output FILE` to choose a destination. [Benchmark guide](benchmarks/README.md) · [Report template](src/harness_lab/report-template.md)

The ML implementation suite runs three Oracle MLOps-Bench problems and shows the results for each problem in one report. With three repeats, it runs nine baseline and nine candidate attempts. Grading the suite requires Linux and bubblewrap. Use `--task release-verification` without `--perspective` for a single data-only benchmark.

To test a full replacement of the project’s `AGENTS.md`, use `--change instructions ./candidate.md`. This uses a temporary file mount on Linux with bubblewrap. The report shows the file diff and whether the rendered instructions contained the selected text.

For the other harnesses, sign in and run the [manual comparison](benchmarks/subscriptions.md).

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

Codex supports native sign-in and an isolated Responses-compatible endpoint backend. Run a separate comparison for each model you want to test. [Supported tasks and extension guide](benchmarks/README.md)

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
