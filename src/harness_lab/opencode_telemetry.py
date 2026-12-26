"""Summarize recognized OpenCode JSONL events without retaining their payloads."""

from collections import Counter
import hashlib
import json
import math

from .trace_actions import ActionLog, command_action

EVENT_TYPES = {"step_start", "step_finish", "tool_use", "text", "reasoning", "error"}


def _count(value):
    return value if type(value) is int and value >= 0 else None


def _sum(values):
    return sum(values) if values and all(value is not None for value in values) else None


def _object(value):
    return value if isinstance(value, dict) else {}


def _step(part):
    tokens = _object(part.get("tokens"))
    cache = _object(tokens.get("cache"))
    cached = _count(cache.get("read"))
    input_tokens = _sum([_count(tokens.get("input")), cached, _count(cache.get("write"))])
    output_tokens = _sum([_count(tokens.get("output")), _count(tokens.get("reasoning"))])
    total = _count(tokens.get("total"))
    cost = part.get("cost")
    # OpenCode defaults cost to zero when pricing is absent.
    cost = cost if type(cost) in (float, int) and 0 < cost < math.inf else None
    if not any((total, input_tokens, output_tokens)):
        # OpenCode also fills missing provider usage breakdowns with zero.
        input_tokens = output_tokens = cached = None
    return {"tokens": total if total else _sum([input_tokens, output_tokens]),
            "input_tokens": input_tokens, "cached_input_tokens": cached,
            "output_tokens": output_tokens, "cost_usd": cost}


def read_usage(events, *, completed=True):
    digest = hashlib.sha256()
    counts = Counter()
    steps = []
    step_open = False
    incomplete_steps = False
    ambiguous_tools = incomplete_actions = session_error = False
    tools = set()
    actions = ActionLog()
    seen_finishes = set()
    with events.open("rb") as stream:
        for line in stream:
            digest.update(line)
            if not line.strip():
                continue
            try:
                event = _object(json.loads(line))
            except (ValueError, RecursionError):
                counts["invalid"] += 1
                continue
            kind = event.get("type")
            if not isinstance(kind, str):
                counts["invalid"] += 1
                continue
            counts[kind if kind in EVENT_TYPES else "other"] += 1
            part = _object(event.get("part"))
            if kind == "step_start":
                incomplete_steps |= step_open or part.get("type") != "step-start"
                step_open = True
            elif kind == "step_finish":
                part_id = part.get("id")
                if isinstance(part_id, str) and part_id:
                    if part_id in seen_finishes:
                        continue
                    seen_finishes.add(part_id)
                incomplete_steps |= not step_open or part.get("type") != "step-finish"
                step_open = False
                steps.append(_step(part))
                session_error |= part.get("reason") == "error"
            elif kind == "tool_use":
                call = part.get("id", part.get("callID"))
                if part.get("type") != "tool" or not isinstance(call, str) or not call:
                    ambiguous_tools = True
                    continue
                if call in tools:
                    continue
                tools.add(call)
                tool, state = part.get("tool"), _object(part.get("state"))
                if state.get("status") not in ("completed", "error"):
                    incomplete_actions = True
                if tool in ("edit", "write", "apply_patch", "multiedit") and state.get("status") == "completed":
                    actions.append("edit")
                elif tool == "bash":
                    command = _object(state.get("input")).get("command")
                    actions.append(command_action(command, _object(state.get("metadata")).get("exit")))
                else:
                    actions.append("other")
    if not counts:
        counts["missing"] = 1
    session_error |= bool(counts["error"])
    complete = (completed and bool(steps) and not
                (step_open or incomplete_steps or counts["invalid"] or counts["other"] or session_error))
    return {
        **{key: _sum([step[key] for step in steps]) if complete else None
           for key in ("tokens", "input_tokens", "cached_input_tokens", "output_tokens", "cost_usd")},
        "agent_turns": len(steps) if complete else None,
        "tool_calls": len(tools) if complete and not ambiguous_tools else None,
        "session_error": session_error,
        "trace": {**actions.export(complete and not ambiguous_tools and not incomplete_actions),
                  "opencode_jsonl": {"sha256": digest.hexdigest(), "events": dict(counts),
                                    "tool_count_complete": complete and not ambiguous_tools}},
    }
