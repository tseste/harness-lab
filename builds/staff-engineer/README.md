# Staff engineer build

The staff engineer build provides project guidance and four advisory roles. The lead uses the judgment, routing, and production ML guides. Specialists receive the same judgment guide, their role instructions, and their assigned skill names. [Judgment](JUDGMENT.md) · [Routing](ROUTING.md) · [Production ML working agreement](production-ml-working-agreement.md)

| Role | Assignment | Supporting skills |
|---|---|---|
| `staff-code-reviewer` | Review consequential behavioral changes before integration | `code-review-excellence` |
| `staff-security-reviewer` | Trace changed trust boundaries and plausible attack paths | `secure-software-engineering`, `privacy-engineering` |
| `ml-release-reviewer` | Assess evaluation evidence, compatibility, and rollback | `verification-methodology`, `dependency-upgrade` |
| `production-investigator` | Compare incident hypotheses and choose a discriminating check | `systematic-debugging`, `site-reliability-engineering` |

The roles are authored adaptations. Their `source` and `relationship` fields record the upstream references. The build references supporting skills by name. Apply reports supporting skills with no local `SKILL.md`, and the harness may also load skills from user profiles or plugins. Use the pinned upstream links to install a supporting skill separately. [Role definitions](roles.json)

## Apply the build

Run from the target project or add `--project PATH`. The CLI accepts the bundled build path or a local build directory with a manifest. Each harness writes its own receipt with the release, manifest and file hashes, and the source commit when installed from a pinned GitHub archive. [Build manifest](manifest.json)

```sh
harness-lab apply --harness codex builds/staff-engineer
```

| Harness | Installed reviewers | Native guidance entry | Guides and receipt |
|---|---|---|---|
| [Codex](codex/) | `.codex/agents/` | `.codex/config.toml` | `.codex/harness-lab/` |
| [Claude Code](claude-code/) | `.claude/agents/` | `.claude/rules/harness-lab.md` | `.claude/harness-lab/` |
| [OpenCode](opencode/) | `.opencode/agents/` | `.opencode/opencode.json` | `.opencode/harness-lab/` |
| [Hermes](hermes/) | `.hermes/skills/` | `.hermes/skills/harness-lab-project-guidance/SKILL.md` | `.hermes/harness-lab/` |

In a trusted project, Codex applies the installed `developer_instructions` with higher priority than that setting in your profile or global configuration. If the project config already sets unmanaged `developer_instructions`, a regular apply stops before writing any files. [Codex project configuration](https://learn.chatgpt.com/docs/config-file/config-basic)

Claude Code loads the project rule alongside other project instructions. Its reviewer frontmatter requests the assigned skills and Read, Glob, and Grep tools. [Claude Code project rules](https://code.claude.com/docs/en/memory#project-rules)

OpenCode loads the guides through its `instructions` array alongside discovered project instructions. The reviewers have permission to use their assigned skills and inspection tools. [OpenCode instructions](https://opencode.ai/docs/instructions#configuration)

For Hermes, apply at the Git checkout root, then run `hermes skills trust /path/to/project` once in your active profile. Ask Hermes to use the `harness-lab-project-guidance` skill when you need the guides. Hermes also discovers the project's existing context files. Each reviewer is an advisory skill. [Hermes project skills](https://hermesagent.com/docs/user-guide/features/skills#project-local-skills) · [Hermes context files](https://hermesagent.com/docs/user-guide/features/context-files)

Run the same apply command to upgrade a recognized build in place. Apply refreshes unchanged files it owns, removes unchanged files it owns that the new release drops, and stops when an existing file or local edit conflicts with an incoming asset.

### Replace existing project configuration

Add `--clean` to replace the selected harness's known project configuration paths, including manual and third-party files. When those paths exist, apply backs them up before replacing them and prints the private backup directory under `$XDG_STATE_HOME/harness-lab` or `~/.local/state/harness-lab`. The backup must be outside the project. Add `--shared` with `--clean` to include `AGENTS.md`, `AGENTS.override.md`, and `.agents/skills` in the backup and reset.

```sh
harness-lab apply --harness codex builds/staff-engineer --clean
```

| Harness | Paths included in the reset |
|---|---|
| Codex | `.codex/config.toml`, `.codex/hooks.json`, and the `agents`, `hooks`, `rules`, and `skills` directories under `.codex/` |
| Claude Code | `CLAUDE.md`, `CLAUDE.local.md`, plus `.claude/CLAUDE.md`, `.claude/settings.json`, `.claude/settings.local.json`, and the `agents`, `commands`, `hooks`, `rules`, and `skills` directories under `.claude/` |
| OpenCode | `opencode.json` and `opencode.jsonc` in the project root and under `.opencode/`, plus the `agent`, `agents`, `command`, `commands`, `hooks`, `mode`, `modes`, `plugin`, `plugins`, `rules`, `skill`, `skills`, `tool`, and `tools` directories under `.opencode/` |
| Hermes | `HERMES.md`, `.hermes.md`, plus `config.yaml`, `config.yml`, `hooks.yaml`, `hooks.yml`, and the `agents`, `hooks`, `rules`, and `skills` directories under `.hermes/` |

The reset also includes the selected harness's Harness Lab guides and receipt. It preserves user profile files, authentication, session history, and other harnesses' own configuration. Apply requires removal of the selected harness's legacy installation before it can proceed. [Previous installations](#previous-installations)

## Uninstall

Use the selected harness's receipt to remove its unchanged installed files and managed guidance. Run from the project or pass `--project PATH`. For a custom build, pass its directory with `--build PATH`.

```sh
harness-lab uninstall codex
```

Uninstall preserves pre-existing files and reports local edits. When edited startup guidance prevents complete removal, it retains the guidance, its guides, and the receipt for retry and exits with status 1. Restore or remove the managed part of the guidance and rerun uninstall. Files backed up during a clean apply remain in the backup directory for manual recovery.

### Previous installations

The earlier release used a shared `.harness-lab/setup.json` receipt. The receipt recorded hashes for both newly installed and pre-existing files. Use `--legacy` when you authorize removal of the selected harness's hash-matching files.

```sh
harness-lab uninstall codex --legacy --project /path/to/project
harness-lab apply --harness codex builds/staff-engineer --project /path/to/project
```

Legacy uninstall keeps files claimed by another harness in the shared receipt and reports edited files it retains.

## Change the build

Edit role instructions or skill assignments in `roles.json`. A skill needs an exact `id`, a concrete `use_when`, and a `source`. Optional `host_ids` map a harness name to its effective installed skill ID. Edit shared policy in the Markdown guides. [Role definitions](roles.json)

Run these commands from the repository root with uv. The default development group includes PyYAML.

```sh
uv run python builds/staff-engineer/build.py
uv run --extra eval python scripts/validate.py
```

The generator updates all four harness definitions and manifest hashes. Review those changes together. The validator checks generated bytes and local Markdown links. Measure skill effectiveness and verify host compatibility separately. When removing a role, remove its obsolete generated files when the generator identifies them.

When changing a published build, use `_file_map_digest` to hash each outgoing harness manifest's mapping of `target` to `sha256`. Add the digests to `_PUBLISHED_FILE_MAPS` so the new CLI recognizes receipts from that publication. [Setup module](../../src/harness_lab/setup.py) · [Development commands](../../README.md#development)
