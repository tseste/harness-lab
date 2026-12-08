# Harness Lab

Benchmark-driven agent setups across harnesses.

```bash
curl -fsSL https://raw.githubusercontent.com/tseste/harness-lab/main/install.sh | sh
harness-lab setup codex
```

Run setup inside your project. It also supports `claude-code`, `opencode`, and `hermes`. Install your harness separately. The installer uses `uv tool install` and obtains uv and Python when needed.

The installer selects the latest stable GitHub release, or `main` when no release exists, then pins the installation to an exact commit. To select a version explicitly:

```bash
curl -fsSL https://raw.githubusercontent.com/tseste/harness-lab/main/install.sh | sh -s -- vX.Y.Z
```

A full 40-character commit hash is also accepted in place of the version.

Setup installs shared engineering guidance and four advisory reviewer roles. It preserves existing project instructions and records installed file hashes. [Setup definitions and guidance](setups/)

## Measure an addition

The evaluator compares the published setup with that setup plus one candidate skill. Current measured execution supports Codex on Linux with bubblewrap and a Responses-compatible model endpoint.

```bash
harness-lab eval --harness codex --task serving --skill ./candidate \
  --repeats 3 --model YOUR_EXACT_MODEL_ID
```

Each trial uses a fresh workspace and profile. Reports compare correctness, time, tokens, and available cost data. Use a saved measured setup as the baseline for the next addition. [Benchmark instructions](benchmarks/README.md)

## Research

The first pilot did not support adopting `verification-methodology`: neither arm completed the release-evidence task. The report records the local model, uneven coverage, and limits of the result. [Measured study](research/2026-12-08-verification-methodology/README.md) · [Research index](research/README.md)
