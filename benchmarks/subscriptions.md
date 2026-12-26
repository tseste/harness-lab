# Evaluate a skill with a subscription

Use the harness's native subscription login for a manual comparison. Compare each harness separately with the same model and settings in both arms. Access and usage limits depend on your plan.

## Prepare on the grading machine

Start in a Harness Lab checkout. Set `skill` to a directory containing `SKILL.md` and its support files, without symlinks. Choose one harness and prepare three attempts per arm. The script starts from the task workspace and adds the skill only to candidate copies.

```sh
set -eu
repo=$(pwd -P)
harness=codex                 # codex, claude-code, opencode, or hermes
skill=/absolute/path/to/candidate
skill_name=$(basename "$skill")
test -f "$skill/SKILL.md"
test -z "$(find "$skill" -type l -print -quit)"
fetched=$(uv run --project "$repo" --locked harness-lab eval --harness codex \
  --task release-verification --fetch-only)
task_dir=$(printf '%s\n' "$fetched" | awk -F '\t' '$1 == "release-verification" { print $2 }')
test -d "$task_dir/workspace"
study=$(mktemp -d "${TMPDIR:-/tmp}/harness-lab-manual.XXXXXX")
mkdir -p "$study/control/skill" "$study/prepared" "$study/returned" "$study/results"
cp -R "$task_dir" "$study/control/task"
cp -R "$skill" "$study/control/skill/$skill_name"
git -C "$repo" rev-parse HEAD > "$study/control/repo-commit.txt"

case "$harness" in
  codex) skill_dir=.agents/skills ;;
  claude-code) skill_dir=.claude/skills ;;
  opencode) skill_dir=.opencode/skills ;;
  hermes) skill_dir=.hermes/skills ;;
  *) exit 1 ;;
esac

for repeat in 1 2 3; do
  for arm in baseline candidate; do
    work="$study/prepared/$arm-$repeat"
    mkdir -p "$work"
    cp -R "$study/control/task/workspace/." "$work/"
    git -c init.templateDir= init -q "$work"
    if [ "$arm" = candidate ]; then
      mkdir -p "$work/$skill_dir"
      test ! -e "$work/$skill_dir/$skill_name"
      cp -R "$study/control/skill/$skill_name" "$work/$skill_dir/"
    fi
  done
done
printf 'Study directory: %s\n' "$study"
```

Keep this checkout and study directory on the grading machine. If your experiment calls for a build in the baseline, explicitly apply the same pinned build to every prepared workspace and retain the receipts with your study records. Freeze the prepared copies before running any sessions. [Apply a build](../builds/staff-engineer/README.md#apply-the-build)

## Run each attempt in a disposable worker

Use a fresh VM or isolated OS account for every attempt. Install the same official harness version in each worker. Copy only one prepared workspace to `$HOME/trial` and the frozen `control/task/prompt.md` to `$HOME/prompt.md`. Keep the repository, verifiers, answers, and every other attempt outside the worker's readable filesystem. Do not copy personal harness configuration, credentials, plugins, or skills into it.

From `$HOME/trial`, use the official login flow with your subscription account. Authenticate each worker normally. Finish login and select the model before timing the task.

| Harness | Subscription login and model selection | Fresh session |
|---|---|---|
| [Codex](https://developers.openai.com/codex/auth) | `codex login`, then **Sign in with ChatGPT**. Select the model in Codex. | `codex` |
| [Claude Code](https://code.claude.com/docs/en/setup) | `claude auth login`, then sign in with your Claude subscription. First launch also offers account setup. Select the same model in both arms. | `claude` |
| [OpenCode](https://github.com/anomalyco/opencode/blob/dev/services/site/src/docs/content/providers.mdx) | Start `opencode --standalone`. Run `/connect`, then **OpenAI → Sign in with ChatGPT**, or connect **OpenCode Go**. Choose the model with `/models`. | `opencode --standalone` |
| [Hermes](https://github.com/NousResearch/hermes-agent/blob/main/website/docs/integrations/providers.md) | Run `hermes model` and select **ChatGPT or Codex Subscription**. Choose the same model in both arms. | `hermes` |

For Hermes, trust the prepared Git checkout in that worker before starting the session.

```sh
cd "$HOME/trial"
hermes skills trust "$PWD"
```

Start a new conversation and paste the complete `$HOME/prompt.md` unchanged. Keep model, reasoning, tools, approvals, and time limit fixed across arms. Record their exact labels and the CLI version. Submit no additional hints. Alternate baseline and candidate attempts to reduce ordering effects.

For example, after authentication and configuration, time an interactive Codex attempt with the following commands. Substitute the corresponding session command above for another harness.

```sh
cd "$HOME/trial"
mkdir -p "$HOME/record"
started=$(date +%s)
codex
printf '%s\n' "$(( $(date +%s) - started ))" > "$HOME/record/wall-seconds.txt"
```

Paste promptly and exit after the final response. This elapsed time includes terminal interaction. Save usage totals and a conversation export or terminal transcript in `$HOME/record` when available. For a noninteractive Codex comparison, use `codex exec --ephemeral --json - < "$HOME/prompt.md"` in both arms.

Exit the session, then copy the regular data files `expected.json`, `actual.csv`, `summary.json`, and `verdict.json` if produced to `returned/baseline-1/` on the grading machine. Copy the timing and session records to `results/baseline-1-session/`. Use the corresponding arm and repeat names for the other attempts.

Manual sessions use the worker's native tool permissions and network settings.

## Grade after the sessions end

On the grading machine, retain the `repo` and `study` variables from preparation. Run both frozen test groups with each returned workspace as the current directory.

```sh
task="$study/control/task"
for repeat in 1 2 3; do
  for arm in baseline candidate; do
    label="$arm-$repeat"
    (
      cd "$study/returned/$label"
      for group in f2p p2p; do
        log="$study/results/$label-$group.log"
        if PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 uv run --project "$repo" --locked --extra eval \
          python -I -m pytest -q -c /dev/null --noconftest -p no:cacheprovider \
          "$task/verifier/test_$group.py" \
          --junitxml="$study/results/$label-$group.xml" > "$log" 2>&1; then
          code=0
        else
          code=$?
        fi
        printf '%s\n' "$code" > "$study/results/$label-$group.exit"
      done
    )
  done
done
```

This data-only fixture has two F2P checks for the verdict and three P2P checks for preserving evidence. An attempt succeeds when all five pass within your time limit. Record missing outputs, timeouts, and infrastructure failures separately. Inspect logs when pytest exits above 1.

Compare successful attempts out of three, F2P/P2P totals, median elapsed time, and reported token totals with their coverage counts. Record unavailable usage or cost as `N/A`. Review the traces for evidence that the candidate was used. Keep prepared inputs and returned outputs with the results so you can review the pilot later.

For automated measurements using your current setup, see the native guides for [Codex](README.md#native-codex) and [OpenCode](README.md#native-opencode).
