# Harness Lab

Harness Lab measures how coding agents perform on pinned benchmarks. Evaluate the Codex or OpenCode configuration you already use or compare it with a skill or instruction change you supply. Reports show correctness, wall time, and reported token use across repeated attempts. You decide what to adopt.

[Open the evaluation guide and interactive run planner](https://tseste.github.io/harness-lab/)

## Installation

On macOS or Linux, run

```sh
curl -fsSL https://raw.githubusercontent.com/tseste/harness-lab/main/install.sh | sh
```

On Windows PowerShell, run

```powershell
irm https://raw.githubusercontent.com/tseste/harness-lab/main/install.ps1 | iex
```

The installers use `uv tool install` with the evaluation extra. They obtain uv and Python 3.11 or newer when needed. Each pins the installer helper and package archive to the same commit from the latest stable GitHub release or, when there is no release, from `main`. If uv reports that its tool bin directory is missing from `PATH`, follow its printed instructions.

To pin the tool yourself, pass a release tag in `vX.Y.Z` form or a full commit hash.

```sh
curl -fsSL https://raw.githubusercontent.com/tseste/harness-lab/main/install.sh | sh -s -- vX.Y.Z
```

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/tseste/harness-lab/main/install.ps1))) -Revision vX.Y.Z
```

## Run an evaluation

Check that `harness-lab apply --help` works before using these commands. Older releases used `setup` to install project guidance. To use the version in this checkout, prefix the examples with `uv run --locked --extra eval` when running from the repository root.

Install Codex or OpenCode separately. The optional preparation command validates the bundled benchmark registry, creates the benchmark cache directory, and checks the selected CLI, grading dependencies, and isolation prerequisites. It leaves project files untouched. Pass `opencode` to prepare an OpenCode evaluation.

```sh
harness-lab setup codex
```

Run `codex login` and choose **Sign in with ChatGPT**. From the project you want to measure, run a native baseline with a model your account supports. If you have configured the endpoint backend, unset `HARNESS_LAB_INFERENCE_URL` first.

```sh
harness-lab eval --harness codex --task release-verification --repeats 3 \
  --model YOUR_MODEL_ID --reasoning-effort low --timeout-seconds 300
```

Native evaluation defaults to the `everyday` profile, which uses a frozen copy of selected user and project settings, instructions, and skills. Add `--profile clean` to keep native sign-in and omit that context. The isolated endpoint backend also starts with a clean profile. Fresh clean runs start from the benchmark workspace without an installed build. [Benchmark guide](benchmarks/README.md)

To compare a skill, supply its directory explicitly. This runs three attempts per arm and adds the skill only to candidate attempts.

```sh
harness-lab eval --harness codex --task release-verification \
  --change skill ./verification-methodology --repeats 3 \
  --model YOUR_MODEL_ID --reasoning-effort low --timeout-seconds 300
```

Use `--change instructions ./candidate.md` to compare a full replacement for the project's `AGENTS.md` with native everyday evaluation on Linux with bubblewrap. Verified native filesystem isolation, the endpoint backend, and executable-code grading also require Linux with bubblewrap. Exploratory native Codex runs on artifact-grading tasks such as `release-verification` work on Windows.

Use `--benchmark ID` to select a pinned release or `--perspective TAG` to select tasks across sources. Use `--dry-run` to preview the selection and trial count or `--fetch-only` to cache the verified benchmark inputs. The runner prints the report and attempt record paths. [Task selection](benchmarks/README.md#select-tasks) · [Report template](src/harness_lab/report-template.md)

OpenCode uses its native provider connection. Connect your provider in OpenCode, then pass the exact `provider/model` ID. Unset `HARNESS_LAB_INFERENCE_URL` before running.

```sh
harness-lab eval --harness opencode --task release-verification --repeats 3 \
  --model PROVIDER/MODEL
```

OpenCode supports the same task selectors, profiles, and supplied changes. Its skill and instruction comparisons are exploratory because OpenCode leaves model exposure unverified. [Native OpenCode guide](benchmarks/README.md#native-opencode)

Use the manual walkthrough for Claude Code and Hermes. [Manual comparisons](benchmarks/subscriptions.md)

## Analyze saved attempts

Run `analyze` on a native `*.attempts.json` file or an endpoint `report.json`. The command reads the saved file and prints Markdown to standard output. You can move the file to another machine and analyze it offline without the evaluation workspace or harness setup.

```sh
harness-lab analyze path/to/report.md.attempts.json
```

The analysis groups outcomes and failed checks by task and arm, using all assigned attempts as the denominator. Evidence links identify attempts and point to their records in the JSON. It shows which tasks qualify for comparison and how completion and check counts changed across repeats. When ordered tool events are available, it also flags patterns in failed attempts, such as a final recorded edit with no recognized test afterward. See [measurement coverage and limits](benchmarks/README.md#read-the-measurements).

## Apply an optional build

Run `apply` from the project you want to configure, or pass `--project PATH`. The bundled staff engineer build includes project guidance and four advisory reviewers for code, security, ML releases, and production investigation. It supports `codex`, `claude-code`, `opencode`, and `hermes`.

```sh
harness-lab apply --harness codex builds/staff-engineer
```

By default, apply preserves existing project configuration and stops when an existing file or local edit conflicts with the build. Add `--clean` to replace the selected harness's project configuration, including manual and third-party files. Apply automatically backs up the replaced files to a private directory outside the project and prints the backup path. Add `--shared` with `--clean` to also reset and back up `AGENTS.md`, `AGENTS.override.md`, and `.agents/skills`. The reset preserves authentication, session history, and other harnesses' own configuration. [Build guide](builds/staff-engineer/README.md)

To remove a build, run `uninstall` from the configured project or pass `--project PATH`. It uses the selected harness's receipt to remove its unchanged installed files and managed guidance. It reports local edits and retains pre-existing files. [Uninstall guide](builds/staff-engineer/README.md#uninstall)

```sh
harness-lab uninstall codex
```

## Development

The [documentation source](docs/index.html) is a static site. Run `python -m http.server --directory docs --bind 127.0.0.1 8000` for a local preview. The planner catalog in `docs/index.html` mirrors the Engineering Index. Run `python -m unittest discover -s tests -p test_documentation.py` in the development environment to check it. To publish an update, copy the contents of `docs/`, including `.nojekyll`, to the root of the `gh-pages` branch.

The build guide covers changes to the bundled guidance and roles. Research reports preserve the measured results and their provenance. [Build guide](builds/staff-engineer/README.md) · [Research](research/README.md)

Run these commands from the repository root. The first run of the benchmark tests needs network access to fill the cache. [Cache settings](benchmarks/README.md#cache-benchmark-tasks)

```sh
uv run --locked --extra eval python scripts/validate.py
uv run --locked --extra eval python -m unittest discover -s tests
uv build
```
