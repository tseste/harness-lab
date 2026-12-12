"""Manage one reversible contribution to each harness's native instructions."""

import hashlib
import json
import re
import tomllib

from .setup_layout import GUIDE_NAMES, guide_directory


# Receipts depend on these renderers and guide paths. Changes to the contribution
# bytes need a new format while the old renderer remains available for uninstall.
_GUIDANCE_FORMAT = 1
_EMPTY_JSON = "{\n}\n"
_JSONC_TOKENS = re.compile(r'"(?:\\.|[^"\\])*"|//[^\r\n]*|/\*.*?\*/', re.DOTALL)
_JSONC_COMMAS = re.compile(r'"(?:\\.|[^"\\])*"|,(?=[ \t\r\n]*[}\]])', re.DOTALL)


def _guides(harness):
    return [f"{guide_directory(harness)}/{name}" for name in GUIDE_NAMES]


def _digest(content):
    return hashlib.sha256(content).hexdigest()


def _checkout_lines(contribution):
    # Git can convert a tracked native entry after setup.
    if b"\r\n" in contribution:
        return contribution.replace(b"\r\n", b"\n")
    return contribution.replace(b"\n", b"\r\n")


def _markers(harness):
    labels = [f"harness-lab:{harness}:{boundary}".encode() for boundary in ("begin", "end")]
    if harness == "codex":
        return tuple(b"# " + label for label in labels)
    return tuple(b"<!-- " + label + b" -->" for label in labels)


def _text_contribution(harness, newline, padding):
    judgment, routing, ml = _guides(harness)
    instructions = (f"Read `{judgment}` for engineering judgment.\n"
                    f"Use `{routing}` when working with specialists.\n"
                    f"Use `{ml}` for production ML changes.")
    if harness == "codex":
        # JSON string quoting is valid TOML for this ASCII instruction text.
        instructions = f"developer_instructions = {json.dumps(instructions)}"
    begin, end = _markers(harness)
    return (newline * padding + begin + newline + instructions.encode().replace(b"\n", newline)
            + newline + end + newline)


def _codex_document(content):
    try:
        return tomllib.loads(content.decode())
    except (UnicodeDecodeError, tomllib.TOMLDecodeError):
        raise ValueError("Invalid TOML in the Codex guidance file.") from None


def _json_document(source):
    """Decode JSONC and locate the root instructions member without rewriting source bytes."""
    clean = _JSONC_TOKENS.sub(lambda match: match[0] if match[0].startswith('"') else " " * len(match[0]), source)

    def trailing_comma(match):
        if match[0] == "," and not clean[:match.start()].rstrip().endswith(("{", "[")):
            return " "
        return match[0]

    clean = _JSONC_COMMAS.sub(trailing_comma, clean)
    if clean.startswith("\ufeff"):
        clean = " " + clean[1:]

    # Python's decoder also accepts these non-JSON number tokens by default.
    def invalid_constant(_):
        raise ValueError

    decoder = json.JSONDecoder(parse_constant=invalid_constant)
    try:
        start = re.search(r"[^ \t\r\n]", clean).start()
        document = decoder.decode(clean)
        if not isinstance(document, dict):
            raise ValueError
        key_offset = array_offset = None
        cursor = start + 1
        keys = set()
        for _ in document:
            cursor += re.search(r"[^ \t\r\n]", clean[cursor:]).start()
            key, after_key = decoder.raw_decode(clean, cursor)
            value_offset = clean.index(":", after_key) + 1
            value_offset += re.search(r"[^ \t\r\n]", clean[value_offset:]).start()
            _, after_value = decoder.raw_decode(clean, value_offset)
            if key == "instructions":
                key_offset, array_offset = cursor, value_offset
            keys.add(key)
            cursor = after_value + len(clean[after_value:]) - len(clean[after_value:].lstrip())
            if clean[cursor] == ",":
                cursor += 1
        if len(keys) != len(document) or clean[cursor:].lstrip()[0] != "}":
            raise ValueError
        entries = document.get("instructions", [])
        if not isinstance(entries, list) or not all(isinstance(value, str) for value in entries):
            raise ValueError
    except (AttributeError, IndexError, RecursionError, ValueError):
        raise ValueError("OpenCode guidance requires a JSON or JSONC object with an optional instructions array of strings.") from None
    return clean, start, key_offset, array_offset, document


def _opencode_document(content):
    try:
        source = content.decode()
    except UnicodeDecodeError:
        raise ValueError("OpenCode guidance requires UTF-8 JSON or JSONC.") from None
    clean, start, key, array, document = _json_document(source)
    return source, clean, start, key, array, document


def _json_contribution(kind, entries, comma):
    paths = ",\n    ".join(json.dumps(path) for path in entries)
    contribution = f'\n  "instructions": [\n    {paths}\n  ]' if kind == "property" else f"\n    {paths}"
    return contribution + ("," if comma else "")


def _owned_bytes(harness, receipt):
    """Recreate the exact contribution from bounded metadata, with no user config in the receipt."""
    info = receipt.get("guidance")
    if (not isinstance(info, dict) or type(info.get("created")) is not bool
            or type(info.get("format")) is not int or info["format"] != _GUIDANCE_FORMAT):
        raise ValueError("Invalid native guidance receipt.")
    kind = info.get("kind")
    if harness == "opencode":
        entries = info.get("entries")
        comma = info.get("comma")
        if (kind not in ("property", "array", "none") or type(comma) is not bool
                or not isinstance(entries, list) or entries != [path for path in _guides(harness) if path in entries]
                or (kind == "property" and (entries != _guides(harness) or (info["created"] and comma)))
                or (kind == "none" and (entries or comma or info["created"]))
                or (kind == "array" and (not entries or info["created"]))):
            raise ValueError("Invalid OpenCode guidance receipt.")
        contribution = b"" if kind == "none" else _json_contribution(kind, entries, comma).encode()
    else:
        newline, padding = info.get("newline"), info.get("padding")
        if (kind != "text" or newline not in ("\n", "\r\n") or type(padding) is not int or padding not in (0, 1, 2)
                or (padding and (harness == "codex" or info["created"]))):
            raise ValueError("Invalid native guidance receipt.")
        contribution = _text_contribution(harness, newline.encode(), padding)
    if _digest(contribution) != receipt.get("guidance_sha256"):
        raise ValueError("Invalid native guidance receipt hash.")
    return info, contribution


def _text_removal(harness, current, contribution):
    begin, end = _markers(harness)
    if begin not in current and end not in current:
        # Removing the markers can leave live references to the installed guides.
        references = current
        if harness == "codex":
            try:
                instructions = _codex_document(current).get("developer_instructions", "")
            except ValueError:
                pass  # Keep dependencies if an invalid config still contains their paths.
            else:
                if isinstance(instructions, str):
                    references = instructions.encode()
        return current, any(path.encode() in references for path in _guides(harness))
    if contribution not in current:
        contribution = _checkout_lines(contribution)
    if current.count(begin) != 1 or current.count(end) != 1 or contribution not in current:
        return current, True
    start = current.index(contribution)
    if start and not contribution.startswith((b"\n", b"\r\n")) and current[start - 1:start] != b"\n":
        return current, True
    updated = current[:start] + current[start + len(contribution):]
    if harness == "codex":
        try:
            if ("developer_instructions" not in _codex_document(current)
                    or "developer_instructions" in _codex_document(updated)):
                return current, True
        except ValueError:
            return current, True
    return updated, False


def _opencode_removal(current, info, contribution):
    if info["kind"] == "none":
        return current, False
    try:
        source, clean, start, key, array, document = _opencode_document(current)
    except ValueError:
        return current, True
    if not any(path in document.get("instructions", []) for path in info["entries"]):
        return current, False
    offset = start + 1 if info["kind"] == "property" else array + 1
    snippet = contribution.decode()
    if not source.startswith(snippet, offset):
        snippet = _checkout_lines(contribution).decode()
    if not source.startswith(snippet, offset):
        return current, True
    after = offset + len(snippet)
    updated = source[:offset] + source[after:]
    try:
        _json_document(updated)
    except ValueError:
        # Appending a user property or array entry to previously empty config adds a comma
        # between the managed contribution and the new entry. That separator can leave too.
        next_token = after + len(clean[after:]) - len(clean[after:].lstrip())
        if clean[next_token:next_token + 1] != ",":
            return current, True
        updated = source[:offset] + source[after:next_token] + source[next_token + 1:]
        try:
            _json_document(updated)
        except ValueError:
            return current, True
    return updated.encode(), False


def uninstall_guidance(harness: str, current: bytes | None, receipt: dict) -> tuple[bytes | None, bool]:
    """Return the file minus its verified contribution and whether edited guidance remains."""
    info, contribution = _owned_bytes(harness, receipt)
    if current is None:
        return None, False
    if harness == "opencode":
        updated, conflict = _opencode_removal(current, info, contribution)
        blank = _EMPTY_JSON.encode()
    else:
        updated, conflict = _text_removal(harness, current, contribution)
        blank = b""
    if info["created"] and updated != current and updated.replace(b"\r\n", b"\n") == blank and not conflict:
        return None, False
    return updated, conflict


def install_guidance(harness: str, current: bytes | None, guide_dir: str,
                     previous: dict | None) -> tuple[bytes, dict]:
    """Add the native contribution and return only the metadata needed to remove it."""
    if guide_dir != guide_directory(harness):
        raise ValueError("Published guidance directory does not match the requested harness.")
    if previous is not None:
        stripped, conflict = uninstall_guidance(harness, current, previous)
        if conflict:
            raise ValueError("Existing managed instructions differ. Reconcile them before setup.")
        if current is not None and current != stripped:
            return current, {key: previous[key] for key in ("guidance", "guidance_sha256")}

    created = current is None
    content = b"" if created else current
    if harness == "opencode":
        source, _, start, key, array, document = _opencode_document(_EMPTY_JSON.encode() if created else current)
        original = document.get("instructions", [])
        added = [path for path in _guides(harness) if path not in original]
        if not added:
            info = {"format": _GUIDANCE_FORMAT, "kind": "none", "created": False, "entries": [], "comma": False}
            return content, {"guidance": info, "guidance_sha256": _digest(b"")}
        kind, offset, comma = ("property", start + 1, bool(document)) if key is None else ("array", array + 1, bool(original))
        snippet = _json_contribution(kind, added, comma)
        content = (source[:offset] + snippet + source[offset:]).encode()
        contribution = snippet.encode()
        info = {"format": _GUIDANCE_FORMAT, "kind": kind, "created": created, "entries": added, "comma": comma}
    else:
        if any(marker in content for marker in _markers(harness)):
            raise ValueError("Existing managed instructions have no matching receipt. Reconcile them before setup.")
        newline = b"\r\n" if b"\r\n" in content and b"\n" not in content.replace(b"\r\n", b"") else b"\n"
        padding = 0
        if harness == "codex":
            if "developer_instructions" in _codex_document(content):
                raise ValueError("Codex developer_instructions already exists. Reconcile that setting before setup.")
        elif content and not content.endswith(newline * 2):
            padding = 1 if content.endswith(newline) else 2
        contribution = _text_contribution(harness, newline, padding)
        content = contribution + content if harness == "codex" else content + contribution
        info = {"format": _GUIDANCE_FORMAT, "kind": "text", "created": created, "newline": newline.decode(), "padding": padding}
    return content, {"guidance": info, "guidance_sha256": _digest(contribution)}
