# Harness Lab

Benchmark-driven agent setups across harnesses. Install shared engineering guidance and reviewers for Codex, Claude Code, OpenCode, and Hermes Agent. Measure a proposed addition before adopting it.

## Install in a project

From a checkout, install the CLI with Python 3.11 or newer. Then run `setup` inside the project you want to configure.

```bash
python3 -m pip install '.[eval]'
cd /path/to/project
harness-lab setup codex
```

Setup also accepts `claude-code`, `opencode`, or `hermes`. It applies the versioned manifest, preserves existing project instructions, and records the installed file hashes. Install your harness separately. [Setup manifests](setups/manifest.json) · [Agent definitions](agent-stack/README.md)

For GitHub releases, the one-command bootstrap uses the release archive and its checksum. This URL becomes available when the release assets are published.

```bash
curl -fsSL https://github.com/tseste/harness-lab/releases/latest/download/install.sh | sh
```

For Hermes, point the installer at the Git checkout root. Run `hermes skills trust /path/to/project` once in your active profile to let Hermes discover the four project-local review skills. [Hermes project skills](https://hermes-agent.nousresearch.com/docs/user-guide/features/skills#project-local-skills)

## Compare setup changes

The first evaluator supports one candidate skill in Codex. The command runs repeated trials of the pinned setup and that setup with the proposed skill. Use `--baseline` to extend a saved measured setup. The report compares task completion, new and preserved behavior, wall time, and reported token use. [Run the benchmark](evals/README.md)

## How the pieces fit

The lead owns the task end to end. It gets the shared guidance, the project's constraints, and descriptions of available specialists. Each specialist gets that same guidance, its own assignment, and skills selected for that assignment. Four advisory roles illustrate the pattern. The [agent guide](agent-stack/README.md) covers skill access and adding another role.

Caveman, Ponytail, Superpowers, Humanizer and document skills are part of the existing day-to-day setup. The six specialist skills in the October proposal are candidates for particular gaps. Choose additions against the outcome of real work, including whether a reviewer catches a material issue and how much extra review it creates. The user's installation versions, preferred dispatch settings and choice of host for a given task are still open. [Stack proposal](PRODUCTION-ML-STACK.md) · [Decision record](DECISIONS.md)

## Research and evidence

The first measured study compares the Codex setup with and without `verification-methodology` on a release-evidence task. [Measured report](research/2026-12-08-verification-methodology/README.md) · [Research index](research/README.md)

The original evaluation gave 50 skills one qualitative scenario each, with one model and one evaluator. It retained 42 candidates for further consideration and dropped eight on performance, overlap or scope. The six suggested specialists came from that set of 42.

| Research artifact | Contents |
|---|---|
| [Skill evaluation](REPORT.md) and [method](METHOD.md) | All 50 decisions, judgments, scenarios and work products. [Retained candidates](KEPT.md) |
| [Workflow report](WORKFLOW-REPORT.md) | Task routing, worked examples and replacements for all eight dropped skills. |
| [Plugin interactions](STACK-DIRECTION.md) and [provenance](PROVENANCE.md) | The roles and interactions of the existing plugins, seven upstream owners and the assistant-authored additions. |
| [Evaluation data](evaluation.json) and [evidence hashes](artifact-hashes.json) | Machine-readable decisions and SHA-256 digests. Original trial files retain their historical environment paths for verification. |

## Build and check

With Python 3.11 or newer and PyYAML installed, regenerate and validate the configurations after editing the shared policy or role manifest.

```bash
python agent-stack/build.py
python setups/build.py
python scripts/validate.py
```

The historical reports have separate generators. Run `python download_sources.py` to fetch the pinned public snapshots, then `python build_report.py` to create the original skill report and evidence ZIP. Finally run `python build_workflow_report.py` to rebuild the workflow tables and their bundle, which includes that ZIP. The source snapshots and generated ZIP files are ignored by Git.
