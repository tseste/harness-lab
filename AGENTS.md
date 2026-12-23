# Repository guidance

Harness Lab measures and explains agent performance. The experiment owner supplies the configurations and decides what to change or adopt. Use the same supplied configuration for repeats and keep results from influencing subsequent trial configurations. Keep analysis read-only. GEPA integration, candidate generation, tuning, automatic promotion, and runtime routing are outside the project's permanent scope. Everyday agent sessions must work independently of Harness Lab.

Read [How to exercise engineering judgment](builds/staff-engineer/JUDGMENT.md) and apply it when working here. On production ML changes, use the [working agreement](builds/staff-engineer/production-ml-working-agreement.md) for the affected release criteria. When working with specialists, use the [delegation guide](builds/staff-engineer/ROUTING.md) and the roles the current host has registered.

Edit [the role definitions](builds/staff-engineer/roles.json), regenerate with `uv run python builds/staff-engineer/build.py`, and run `uv run --extra eval python scripts/validate.py`. The [build guide](builds/staff-engineer/README.md) covers development commands.

Keep saved benchmark results and their recorded provenance intact. Earlier screening artifacts and superseded proposals remain in Git history.
