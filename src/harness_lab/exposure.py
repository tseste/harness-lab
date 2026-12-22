"""Evidence for the skill the agent could discover in an attempt."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re


SKILL_LINE = re.compile(r"^- (.+?): .* \(file: (.+)\)$", re.MULTILINE)
SKILL_ROOT = re.compile(r"^- `([^`]+)` = `([^`]+)`$", re.MULTILINE)


def skill_name(path):
    """Read the top-level name in SKILL.md, with a directory fallback."""
    lines = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    if lines and lines[0].strip() == "---" and "---" in lines[1:]:
        for line in lines[1:lines.index("---", 1)]:
            if line.startswith("name:"):
                value = line.removeprefix("name:").strip()
                if value.startswith('"'):
                    try:
                        value, _ = json.JSONDecoder().raw_decode(value)
                    except ValueError:
                        break
                elif value.startswith("'"):
                    match = re.match(r"^'((?:[^']|'')*)'", value)
                    value = match[1].replace("''", "'") if match else ""
                else:
                    value = re.split(r"\s+#", value, maxsplit=1)[0].strip()
                if value:
                    return value
    return path.parent.name


def prompt_skill_paths(texts, workspace):
    """Read skill names and resolve the path aliases in Codex prompt blocks."""
    skills = []
    for text in texts:
        if not text.startswith("<skills_instructions>"):
            continue
        roots = dict(SKILL_ROOT.findall(text))
        for name, value in SKILL_LINE.findall(text):
            path = Path(value)
            root, _, suffix = value.partition("/")
            if root in roots:
                path = Path(roots[root]) / suffix
            elif re.fullmatch(r"r\d+", root):
                path = None
            if path is not None and not path.is_absolute():
                path = workspace / path
            skills.append((name, path))
    return skills


def skill_identity(entry, workspace, source_path=None):
    path = Path(entry["path"])
    if not path.is_absolute():
        path = workspace / path
    location = "./" + path.relative_to(workspace).as_posix() if path.is_relative_to(workspace) else str(path)
    digest = None
    try:
        source = None
        if path.name == "SKILL.md" and ".." not in path.parts:
            if source_path is not None:
                source = source_path(path)
            elif path.is_relative_to(workspace):
                source = path
        if source is not None and source.resolve(strict=True) == source and source.is_file():
            with source.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
    except (OSError, ValueError, RuntimeError):
        pass
    return dict(name=entry["name"], scope=entry["scope"], path=location, sha256=digest)


def skill_exposure(name, digest, entries, prompt, workspace, *, source_path=None, expected_path=None):
    """Check that registry and prompt discovery agree on the supplied skill."""
    matching = [entry for entry in entries or () if entry.get("name") == name and entry.get("enabled") is True]
    matches = [skill_identity(entry, workspace, source_path) for entry in matching
               if all(isinstance(entry.get(key), str) and entry[key] for key in ("path", "scope"))]
    in_prompt = [item for item in prompt or () if (item if isinstance(item, str) else item[0]) == name]
    if len(matching) > 1 or len(in_prompt) > 1:
        status = "duplicate"
    elif entries is None or prompt is None or len(matching) != len(matches):
        status = "unknown"
    elif not matching:
        status = "mismatch" if in_prompt else "missing"
    elif not in_prompt:
        status = "not_in_prompt"
    else:
        path = workspace / matches[0]["path"]
        prompt_path = path if isinstance(in_prompt[0], str) else in_prompt[0][1]
        sha256 = matches[0]["sha256"]
        if ((prompt_path is not None and Path(prompt_path) != path)
                or (expected_path is not None and path != expected_path)
                or (sha256 is not None and digest is not None and sha256 != digest)):
            status = "mismatch"
        elif sha256 is None or prompt_path is None:
            status = "unknown"
        else:
            status = "available"
    return dict(name=name, status=status, matches=matches, invocation="unknown")


def observed_skill_changes(baseline, candidate):
    """Classify each pair by the selected skill's observed identity."""
    changes = []
    for before, after in zip(baseline, candidate):
        before, after = before.get("skill_exposure", {}), after.get("skill_exposure", {})
        if before.get("name") != after.get("name") or after.get("status") != "available":
            changes.append("unverified")
        elif before.get("status") == "missing":
            changes.append("addition")
        elif before.get("status") == "available":
            old, new = before["matches"][0]["sha256"], after["matches"][0]["sha256"]
            changes.append("replacement" if old != new else "identical")
        else:
            changes.append("unverified")
    return changes


def comparison_warning(baseline, candidate, *, change_type=None):
    """Explain why attempt data cannot support a claim about the configured change."""
    rows = [*baseline, *candidate]
    reasons = []
    if any(row.get("isolation") != "verified" for row in rows):
        reasons.append("Attempt isolation could not be verified.")
    if len({row.get("profile") for row in rows}) > 1:
        reasons.append("Attempt profiles differ.")
    if change_type == "skill" or any("skill_exposure" in row for row in rows):
        def identities(arm):
            return {(exposure["name"], match["sha256"])
                    for row in arm if (exposure := row.get("skill_exposure", {})).get("status") == "available"
                    for match in exposure["matches"]}

        changes = set(observed_skill_changes(baseline, candidate))
        if (len(baseline) != len(candidate) or changes not in ({"addition"}, {"replacement"})
                or len(identities(baseline)) > 1 or len(identities(candidate)) != 1):
            reasons.append("Skill discovery did not verify a distinct addition or replacement in every trial pair.")
    if change_type == "instructions":
        def instructions_seen(arm):
            return {row["observed"].get("Selected AGENTS.md") for row in arm}

        old, new = instructions_seen(baseline), instructions_seen(candidate)
        if (len(baseline) != len(candidate) or len(old) != 1 or len(new) != 1 or old == new
                or not all(values and values[0].startswith("Full text observed (") for values in old | new)
                or any(before["observed"].get("Project instructions") == after["observed"].get("Project instructions")
                       for before, after in zip(baseline, candidate))):
            reasons.append("Prompt diagnostics did not verify a distinct instruction change in every trial pair.")
    return " ".join(reasons) or None
