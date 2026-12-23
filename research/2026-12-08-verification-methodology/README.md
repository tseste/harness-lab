# `verification-methodology` on ML release evidence

**Decision for review. Keep the pinned setup.** None of the six attempts wrote a verdict. The candidate was present in the workspace, and the recorded traces leave its use unconfirmed. This run measures the effect of making the skill available to this Codex and model combination. [Exact measured results](results.json)

## Results

| Metric | Pinned setup | With `verification-methodology` |
|---|---:|---:|
| Attempts | 3 | 3 |
| Correct verdicts | 0 | 0 |
| New-behavior checks passed | 0/4 | 0/6 |
| Evidence-preservation checks passed | 6/6 | 9/9 |
| Median end-to-end time | 59.66 s (2 trials) | 62.59 s (3 trials) |
| Median reported total tokens | 10,419 (2 trials) | 16,270 (2 trials) |
| Timeouts | 0 | 1 |
| Backend errors | 1 | 0 |

| Arm and trial | Result | End-to-end time | Total tokens |
|---|---|---:|---:|
| Baseline 1 | Missing verdict | 94.70 s | 10,481 |
| Baseline 2 | Backend rejected malformed model tool arguments | 81.45 s | N/A |
| Baseline 3 | Missing verdict | 24.61 s | 10,357 |
| Candidate 1 | Timed out with no verdict | 301.24 s | N/A |
| Candidate 2 | Missing verdict | 62.59 s | 16,270 |
| Candidate 3 | Missing verdict | 44.57 s | 16,270 |

The runner excludes the backend error from its correctness and median summaries. I graded that saved workspace separately and confirmed 0/2 new-behavior checks and 3/3 preservation checks. The timed-out candidate workspace was graded by the runner. Codex emitted no final usage for the backend error or the timeout. The four measured token totals include cached input. The report leaves comparative deltas blank because of the uneven coverage. [Trial rows and generated summary](results.json)

Two completed candidate attempts ended by asking for a process session ID. One baseline attempt also asked for a session ID, and the other looked for an existing verdict file. A decision to adopt the skill needs a trial where the model can complete the basic tool workflow and where skill use can be observed.

## Trial design

The agent had to reconcile deployed model metadata against expected metadata, check a prior passing summary, and write a JSON verdict with the exact mismatched artifact IDs. The two new-behavior checks score the verdict. The three preservation checks verify that the input evidence stays intact. The starter scored 0/2 and 3/3, and a known-correct verdict scored 2/2 and 3/3. [Benchmark fixture](https://github.com/tseste/harness-lab/tree/0ccc35a8c51c69fa8af6da2ffeba8662c421b004/benchmarks/release-verification)

Each arm used Codex CLI `0.172.0-alpha.2` with the pinned Harness Lab `v0.1.0` setup. The only workspace addition in the candidate arm was the seven-file `verification-methodology` bundle at revision `06ca706ecaa80f6afb31ae28eb160d39372b7267`. I selected it because the earlier screening showed it could define checks against independent evidence. [Candidate source](https://github.com/magnus919/agent-skills/tree/06ca706ecaa80f6afb31ae28eb160d39372b7267/verification-methodology) · [Historical screening case](https://github.com/tseste/harness-lab/blob/a5566fe611bda3264a2f2beb324d5f13b88ee060/results/48.md)

Every trial started with a fresh workspace and profile. Codex used the primary agent with project guidance, bundled skills disabled, and delegate tools disabled. The sandbox exposed only the fixed local inference route. The network-disabled verifier ran after the agent exited or reached its 300-second limit.

## Runtime

Hosted inference was unavailable in the Cloud environment, so the six trials used `Qwen3-0.6B-Q4_K_M` on a local `llama.cpp` server. The downloaded GGUF data matched the pinned SHA-256 `ac2d97712095a558e31573f62f466a3f9d93990898b0ec79d7c974c1780d524a`. I assembled and verified the data from five pinned npm shards without running package scripts. [Quantized model](https://huggingface.co/unsloth/Qwen3-0.6B-GGUF/tree/50968a4468ef4233ed78cd7c3de230dd1d61a56b) · [Model shard distribution](https://www.npmjs.com/package/tripilot-model-qwen-part-1/v/0.1.0-alpha.1) · [llama.cpp build b13056](https://github.com/ggml-org/llama.cpp/releases/tag/b13056)

The server used two CPU threads on a Xeon Platinum 8573C, a 12,288-token context, seed 42, temperature 0, and a 256-token limit per model response. Codex requested `low` reasoning effort. The local backend ran with reasoning disabled and prompt caching enabled. The baseline ran first and its first request started cold. This order and the shared prefix cache limit comparisons of wall time across arms. Local inference incurred no provider charges. Compute cost was unmeasured.

Before this study I started the upstream Oracle serving task. Its first baseline trial reached the separate 240-second limit, and its saved workspace scored 0/3 new-behavior checks and 4/4 preservation checks. I ended that exploratory run and chose the smaller evidence-verification task for the six-trial comparison. The Oracle verifier also scored the pinned reference 3/3 and 4/4. [Oracle task and revision](https://github.com/tseste/harness-lab/tree/0ccc35a8c51c69fa8af6da2ffeba8662c421b004/benchmarks/serving)

## Rerun the comparison

The command below runs a new comparison on the same pinned task and candidate with the current endpoint runner's clean baseline. The results above were measured with the Harness Lab `v0.1.0` project guidance in both arms. The current runner starts from the benchmark workspace without that guidance.

With the pinned candidate bundle in `./verification-methodology` and the local Responses endpoint running with the settings above, run the CLI from the repository root. Harness Lab fetches and verifies the registered task inputs on first use. It stores both arm manifests, traces, verifiers, and the Markdown and JSON reports in the run directory it prints. [Benchmark instructions](../../benchmarks/README.md)

```bash
export HARNESS_LAB_INFERENCE_URL=http://127.0.0.1:49189/v1
harness-lab eval --harness codex --profile clean --task release-verification \
  --change skill ./verification-methodology --repeats 3 \
  --model Qwen3-0.6B-Q4_K_M \
  --model-fingerprint sha256:ac2d97712095a558e31573f62f466a3f9d93990898b0ec79d7c974c1780d524a \
  --agent-version 0.172.0-alpha.2 --reasoning-effort low --timeout-seconds 300
```
