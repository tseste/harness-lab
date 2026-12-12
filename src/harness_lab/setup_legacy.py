"""Opt-in cleanup for the v0.1.0 published project layout."""

from __future__ import annotations

import json
from pathlib import Path
import re

from .setup import (
    _atomic_write,
    _checkout_text_variant,
    _read_json,
    _read_optional,
    _safe_destination,
    sha256,
)

LEGACY_STATE = ".harness-lab/setup.json"
_BEGIN = b"<!-- harness-lab:begin -->"
_END = b"<!-- harness-lab:end -->"
_RETIRED_DIGESTS = "retired_shared_digests"
_DIGEST = re.compile(r"[0-9a-f]{64}")

# Keep this layout independent of the current bundled manifests.
_ROLES = ("ml-release-reviewer", "production-investigator", "staff-code-reviewer",
          "staff-security-reviewer")
_ROLE_PATHS = {
    "codex": {f".codex/agents/{role}.toml" for role in _ROLES},
    "claude-code": {f".claude/agents/{role}.md" for role in _ROLES},
    "opencode": {f".opencode/agents/{role}.md" for role in _ROLES},
    "hermes": {f".hermes/skills/{role}/SKILL.md" for role in _ROLES},
}
_GUIDES = {".agent-setup/JUDGMENT.md", ".agent-setup/ROUTING.md",
           ".agent-setup/production-ml-working-agreement.md"}
_CONTEXTS = {
    "codex": {"AGENTS.md"},
    "claude-code": {"CLAUDE.md"},
    "opencode": {"AGENTS.md"},
    "hermes": {".hermes.md", "HERMES.md", "AGENTS.override.md", "AGENTS.md", "agents.md",
               "CLAUDE.md", ".cursorrules"},
}
_SHARED_PATHS = _GUIDES.union(*_CONTEXTS.values())


def _is_digest(value: object) -> bool:
    return isinstance(value, str) and _DIGEST.fullmatch(value) is not None


def _read_state(project: Path) -> tuple[Path, dict]:
    path = _safe_destination(project, LEGACY_STATE)
    if not path.exists():
        return path, {"harnesses": {}}
    state = _read_json(path)
    records = state.get("harnesses")
    if not isinstance(records, dict):
        raise ValueError(f"Invalid harnesses in legacy setup receipt: {path}")
    for harness, record in records.items():
        if (harness not in _ROLE_PATHS or not isinstance(record, dict) or
                record.get("harness") != harness):
            raise ValueError(f"Invalid harness in legacy setup receipt: {harness!r}")
        context = record.get("instructions")
        if (not isinstance(context, str) or context not in _CONTEXTS[harness] or
                not _is_digest(record.get("guidance_sha256"))):
            raise ValueError(f"Invalid instructions in legacy setup receipt for {harness}: {context!r}")
        files = record.get("files")
        if not isinstance(files, dict):
            raise ValueError(f"Invalid files in legacy setup receipt for {harness}")
        for target, digest in files.items():
            if (target not in _GUIDES and target not in _ROLE_PATHS[harness]) or not _is_digest(digest):
                raise ValueError(f"Invalid file in legacy setup receipt for {harness}: {target!r}")
    history = state.get(_RETIRED_DIGESTS, {})
    if not isinstance(history, dict):
        raise ValueError(f"Invalid shared digest history in legacy setup receipt: {path}")
    for target, digests in history.items():
        if (target not in _SHARED_PATHS or not isinstance(digests, list) or
                not all(_is_digest(digest) for digest in digests)):
            raise ValueError(f"Invalid shared digest history in legacy setup receipt: {target!r}")
    return path, state


def has_legacy_setup(project: Path, harness: str) -> bool:
    """Check for a published legacy record without changing the project."""
    _, state = _read_state(project)
    return harness in state["harnesses"]


def _without_guidance(content: bytes, digests: set[str]) -> bytes | None:
    """Return surrounding bytes, or None if legacy guidance remains unresolved."""
    if _BEGIN not in content and _END not in content:
        if any(guide.encode() in content for guide in _GUIDES):
            return None
        return content
    if content.count(_BEGIN) != 1 or content.count(_END) != 1:
        return None
    start = content.index(_BEGIN)
    end = content.index(_END) + len(_END)
    if end <= start or (start > 0 and content[start - 1:start] != b"\n"):
        return None
    if content.startswith(b"\r\n", end):
        end += 2
    elif content.startswith(b"\n", end):
        end += 1
    else:
        return None
    block = content[start:end]
    if sha256(block) not in digests and sha256(block.replace(b"\r\n", b"\n")) not in digests:
        return None
    return content[:start] + content[end:]


def _references(record: dict) -> dict[str, str]:
    return {record["instructions"]: record["guidance_sha256"], **record["files"]}


def uninstall_legacy(project: Path, harness: str) -> tuple[bool, list[str], str | None]:
    """Remove a legacy setup after the caller has confirmed explicit opt-in."""
    path, state = _read_state(project)
    records = state["harnesses"]
    record = records.pop(harness, None)
    if record is None:
        return False, [], None

    remaining: dict[str, set[str]] = {}
    for other in records.values():
        for target, digest in _references(other).items():
            remaining.setdefault(target, set()).add(digest)
    history = {target: set(digests) for target, digests in state.get(_RETIRED_DIGESTS, {}).items()}
    changes: list[tuple[str, bytes, bytes | None]] = []
    kept = []
    unresolved_guidance = None
    # Process the instructions before their dependencies. If detaching the
    # guidance fails, the guides referenced by the block must remain available.
    for target, digest in _references(record).items():
        if target in remaining:
            # A newer install may have updated a shared file while earlier
            # records continued to name its prior digest.
            history.setdefault(target, set()).add(digest)
            continue
        if unresolved_guidance and target in _GUIDES:
            continue
        content = _read_optional(_safe_destination(project, target))
        if content is None:
            continue
        digests = {digest} | history.get(target, set())
        if target == record["instructions"]:
            updated = _without_guidance(content, digests)
            if updated is None:
                unresolved_guidance = target
            elif updated != content:
                changes.append((target, content, updated or None))
        elif sha256(content) in digests or _checkout_text_variant(target, content, None, digests):
            changes.append((target, content, None))
        else:
            kept.append(target)

    for target, previous, updated in changes:
        destination = _safe_destination(project, target)
        if _read_optional(destination) != previous:
            raise ValueError(f"Setup changed during the operation. Retry after checking {target}.")
        if updated is None:
            destination.unlink()
        else:
            _atomic_write(destination, updated)

    if unresolved_guidance:
        return True, sorted(kept), unresolved_guidance

    if records:
        outstanding = {
            target: sorted(digests - remaining[target])
            for target, digests in history.items()
            if target in remaining and digests - remaining[target]
        }
        state.pop(_RETIRED_DIGESTS, None)
        if outstanding:
            state[_RETIRED_DIGESTS] = outstanding
        _atomic_write(path, (json.dumps(state, indent=2, sort_keys=True) + "\n").encode())
    else:
        path.unlink(missing_ok=True)
    return True, sorted(kept), None
