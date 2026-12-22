# Repository guidance

Harness Lab measures and explains agent performance. The experiment owner supplies the configurations and decides what to change or adopt. Use the same supplied configuration for repeats and keep results from influencing subsequent trial configurations. Keep analysis read-only. GEPA integration, candidate generation, tuning, automatic promotion, and runtime routing are outside the project's permanent scope. Everyday agent sessions must work independently of Harness Lab.

Read [How to exercise engineering judgment](setups/JUDGMENT.md) and apply it when working here. On production ML changes, use the [working agreement](setups/production-ml-working-agreement.md) for the affected release criteria. When working with specialists, use the [delegation guide](setups/ROUTING.md) and the roles the current host has registered.

Edit role definitions in [setups/roles.json](setups/roles.json), regenerate with `uv run python setups/build.py`, and run `uv run --extra eval python scripts/validate.py`. The [setup guide](setups/README.md) covers development commands.

Keep saved benchmark results and their recorded provenance intact. Earlier screening artifacts and superseded proposals remain in Git history.
