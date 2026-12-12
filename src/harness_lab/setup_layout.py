"""Project-relative native paths accepted by the setup and receipt readers."""

PROJECT_LAYOUT = {
    "codex": (".codex", ".codex/config.toml", ".agents/skills"),
    "claude-code": (".claude", ".claude/rules/harness-lab.md", ".claude/skills"),
    "opencode": (".opencode", ".opencode/opencode.json", ".opencode/skills"),
    "hermes": (".hermes", ".hermes/skills/harness-lab-project-guidance/SKILL.md", ".hermes/skills"),
}
HARNESSES = tuple(PROJECT_LAYOUT)
GUIDE_NAMES = ("JUDGMENT.md", "ROUTING.md", "production-ml-working-agreement.md")


def guide_directory(harness: str) -> str:
    return f"{PROJECT_LAYOUT[harness][0]}/harness-lab"
