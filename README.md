# Harness Lab

Harness Lab installs versioned project setups for Codex, Claude Code, OpenCode, and Hermes. Measure your current Codex setup or compare it with a proposed skill or instruction change.

Evaluations measure and explain agent performance. You supply the configurations and decide what to change or adopt. Repeats hold those configurations fixed, and results never drive automatic optimization. Everyday agent sessions work independently of Harness Lab.

## Features

- **Install versioned project guidance.** `harness-lab setup` adds the selected harness’s guidance and reviewers. The harness’s `setup.json` receipt records the release, file hashes, and the source commit when installed from a pinned GitHub archive.
- **Check for regressions.** Grade what the candidate is supposed to improve and what it needs to preserve.
- **Build on a measured setup.** Review correctness, wall time, and reported token use before adopting a change. The isolated endpoint runner can also compare against a compatible saved run.

## Installation

macOS and Linux:

```sh
curl -fsSL https://raw.githubusercontent.com/tseste/harness-lab/main/install.sh | sh
```

Windows PowerShell:

```powershell
irm https://raw.githubusercontent.com/tseste/harness-lab/main/install.ps1 | iex
```

Both installers use `uv tool install` with the evaluation extra, including pytest. They obtain uv and Python 3.11 or newer when needed. Each resolves the latest stable GitHub release to an exact commit and falls back to the current commit on `main` when there’s no release. The installer helper and package archive come from that same commit.

If the tool bin directory is missing from `PATH`, follow uv's printed PATH instruction.

To pin an installation, pass a tag in `vX.Y.Z` form or a full commit hash.

```sh
curl -fsSL https://raw.githubusercontent.com/tseste/harness-lab/main/install.sh | sh -s -- vX.Y.Z
```

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/tseste/harness-lab/main/install.ps1))) -Revision vX.Y.Z
```

Installation, project setup, and exploratory Codex release-verification runs work natively on Windows. Verified native filesystem isolation, the endpoint runner, and executable-code grading use Linux and bubblewrap.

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

### Evaluate a setup

Run `codex login` once and choose **Sign in with ChatGPT**. From the project whose setup you want to measure, run a native baseline with a model your Codex account supports. If you have configured the isolated endpoint runner, unset `HARNESS_LAB_INFERENCE_URL` first.

```sh
harness-lab eval --harness codex --task release-verification --repeats 3 \
  --model YOUR_MODEL_ID --reasoning-effort low --timeout-seconds 300
```

Supply a skill to compare it with your current setup on the same benchmark.

```sh
harness-lab eval --harness codex --task release-verification \
  --change skill ./verification-methodology --repeats 3 \
  --model YOUR_MODEL_ID --reasoning-effort low --timeout-seconds 300
```

`--repeats 3` runs three attempts per problem with the current setup, plus three with the supplied change when comparing. Add `--profile clean` to run with native Codex sign-in and without your usual user and project context.

The runner prints the Markdown report path and the path to the adjacent `<report>.attempts.json` records. Use `--output FILE` to choose where to save the report. [Benchmark guide](benchmarks/README.md) · [Report template](src/harness_lab/report-template.md)

Select a pinned release with `--benchmark ID` or tasks across sources with `--perspective TAG`. Evaluations cache verified benchmark files on first use. Add `--dry-run` to preview the selection and attempt count without downloads, or `--fetch-only` to warm the cache without a model. [Benchmark selection](benchmarks/README.md#select-tasks) · [Cache settings](benchmarks/README.md#cache-benchmark-tasks)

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
- [`research/`](research/) holds measured reports and their recorded results, including the [historical Qwen3 0.6B pilot](research/2026-12-08-verification-methodology/README.md).

## Development

Run the validator, tests, and package build with uv. The first run of the benchmark tests needs network access to fill the cache. [Cache settings](benchmarks/README.md#cache-benchmark-tasks)

```sh
uv run --locked --extra eval python scripts/validate.py
uv run --locked --extra eval python -m unittest discover -s tests
uv build
```
