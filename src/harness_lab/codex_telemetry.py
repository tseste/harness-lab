"""Extract counts and usage without retaining prompts, responses or tool arguments."""

from collections import Counter
from contextlib import nullcontext
import hashlib
import json
import math
import threading

from .trace_actions import ActionLog, command_action


USAGE_KEYS = ('input_tokens', 'cached_input_tokens', 'output_tokens', 'cost_usd')
TOOL_TYPES = {
    'command_execution', 'file_change', 'mcp_tool_call', 'web_search',
    'collab_tool_call', 'image_view',
}
ITEM_TYPES = TOOL_TYPES | {'agent_message', 'reasoning', 'todo_list', 'error'}
EVENT_TYPES = {
    'thread.started', 'turn.started', 'turn.completed', 'turn.failed', 'error', 'token_count',
    'item.started', 'item.updated', 'item.completed',
}
QUOTA_FIELDS = {
    'limit_requests', 'remaining_requests', 'limit_tokens', 'remaining_tokens',
    'primary_used_percent', 'secondary_used_percent',
    'primary_window_minutes', 'secondary_window_minutes',
    'primary_reset_at', 'secondary_reset_at',
}


def _object(value):
    return value if isinstance(value, dict) else {}


def _count(value):
    return value if type(value) is int and value >= 0 else None


def _amount(value):
    if type(value) is int:
        return _count(value)
    if type(value) is float and math.isfinite(value) and value >= 0:
        return value
    return None


def _quota(value):
    return {key: value[key] for key in sorted(QUOTA_FIELDS & value.keys())
            if _amount(value[key]) is not None}


def _usage(record):
    usage = _object(record.get('usage'))
    cached = usage.get('cached_input_tokens',
                       _object(usage.get('input_tokens_details')).get('cached_tokens'))
    result = {
        'input_tokens': _count(usage.get('input_tokens')),
        'cached_input_tokens': _count(cached),
        'output_tokens': _count(usage.get('output_tokens')),
        'cost_usd': _amount(usage.get('cost_usd', record.get('cost_usd'))),
    }
    if (result['input_tokens'] is not None and result['cached_input_tokens'] is not None
            and result['cached_input_tokens'] > result['input_tokens']):
        result['cached_input_tokens'] = None
    return result


def _totals(records):
    totals = dict.fromkeys(USAGE_KEYS)
    for key in USAGE_KEYS:
        values = [record[key] for record in records]
        if values and all(value is not None for value in values):
            try:
                totals[key] = _amount(sum(values))
            except OverflowError:
                pass
    return totals


def read_usage(events):
    """Read exec JSONL user-turn totals and count distinct tool invocations."""
    digest = hashlib.sha256()
    kinds = Counter()
    items = Counter()
    tools = {}
    tool_finishes = set()
    actions = ActionLog()
    usage_records = []
    quota = None
    user_turn_open = False
    started_turns = 0
    closed_turns = 0
    ambiguous_turns = False
    ambiguous_tools = False
    seen_turn_ids = set()
    try:
        source = events.open('rb')
    except FileNotFoundError:
        source = nullcontext(())
        kinds['missing'] = 1
    with source as lines:
        for line in lines:
            digest.update(line)
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except (ValueError, RecursionError):
                kinds['invalid'] += 1
                continue
            kind = _object(event).get('type')
            if not isinstance(kind, str):
                kinds['invalid'] += 1
                continue
            kinds[kind if kind in EVENT_TYPES else 'other'] += 1
            quota = _quota(_object(event.get('quota'))) or quota
            if kind == 'turn.started':
                ambiguous_turns |= user_turn_open
                user_turn_open = True
                started_turns += 1
            elif kind in {'turn.completed', 'turn.failed'}:
                turn_id = event.get('turn_id')
                if isinstance(turn_id, str) and turn_id:
                    if turn_id in seen_turn_ids:
                        continue
                    seen_turn_ids.add(turn_id)
                elif not user_turn_open and closed_turns:
                    ambiguous_turns = True
                closed_turns += 1
                user_turn_open = False
                usage_records.append(_usage(event))
            elif kind.startswith('item.'):
                item = _object(event.get('item'))
                item_kind = item.get('type')
                if not isinstance(item_kind, str) or item_kind not in ITEM_TYPES:
                    items['other'] += 1
                    ambiguous_tools = True
                    continue
                items[item_kind] += 1
                if item_kind not in TOOL_TYPES:
                    continue
                item_id = item.get('id')
                if not isinstance(item_id, str) or not item_id:
                    ambiguous_tools = True
                    continue
                if tools.setdefault(item_id, item_kind) != item_kind:
                    ambiguous_tools = True
                if kind == 'item.completed' and item_id not in tool_finishes:
                    tool_finishes.add(item_id)
                    if item_kind == 'file_change' and item.get('status') == 'completed':
                        actions.append('edit')
                    elif item_kind == 'command_execution':
                        actions.append(command_action(item.get('command'), item.get('exit_code')))
                    else:
                        actions.append('other')
    complete_usage = not (kinds['missing'] or kinds['invalid'] or ambiguous_turns or user_turn_open)
    complete_tools = (complete_usage and started_turns > 0 and started_turns == closed_turns
                      and not ambiguous_tools and tools.keys() == tool_finishes)
    return {
        **_totals(usage_records if complete_usage else []),
        'tool_calls': len(tools) if complete_tools else None,
        # A Codex exec turn may contain several separate model responses.
        'agent_turns': None,
        'quota': quota,
        'trace': {**actions.export(complete_tools and not any(kinds[k] for k in ('other', 'error', 'turn.failed'))),
                  'codex_jsonl': {'sha256': digest.hexdigest(), 'events': dict(kinds),
                                 'items': dict(items), 'tool_count_complete': complete_tools}},
    }


class ResponseTelemetry:
    """Collect response boundaries and usage independently of the Codex user turn."""

    def __init__(self, max_frame_bytes):
        self.lock = threading.Lock()
        self.max_frame_bytes = max_frame_bytes
        self.attempts = []
        self.quota = None

    def begin(self, path):
        attempt = _ResponseObservation(self, path)
        with self.lock:
            self.attempts.append(attempt)
        return attempt

    def merge(self, native):
        with self.lock:
            attempts = [(attempt.path, attempt.result) for attempt in self.attempts]
            quota = self.quota
        responses = {}
        incomplete = Counter()
        completed_models = set()
        missing_terminals = 0
        for path, result in attempts:
            if result is None:
                incomplete[path] += 1
                missing_terminals += 1
                continue
            response_id, usage, completed = result
            if not completed:
                incomplete[path] += 1
            elif path == '/responses':
                completed_models.add(response_id)
            key = path, response_id
            if key in responses:
                for metric in USAGE_KEYS:
                    if responses[key][metric] != usage[metric]:
                        responses[key][metric] = None
            else:
                responses[key] = usage.copy()
        result = dict(native)
        if attempts:
            totals = _totals(list(responses.values()) if not missing_terminals else [])
            if not incomplete:
                # The CLI can report a field that the API omits. Use a single total
                # per field without adding overlapping observations.
                for key in USAGE_KEYS:
                    if totals[key] is None:
                        totals[key] = native[key]
            result.update(totals)
            if completed_models and not incomplete['/responses']:
                result['agent_turns'] = len(completed_models)
        result['quota'] = quota or native['quota']
        result['trace'] = {**native['trace'], 'responses_api': {
            'requests': len(attempts), 'model_responses_observed': len(completed_models),
            'incomplete_observations': sum(incomplete.values()),
        }}
        return result


class _ResponseObservation:
    """Inspect bounded frames while the caller streams the original bytes."""

    def __init__(self, telemetry, path):
        self.telemetry = telemetry
        self.path = path
        self.result = None
        self.mode = None
        self.pending = b''
        self.frame = []
        self.frame_bytes = 0

    def start(self, status, headers):
        quota = {}
        for key in QUOTA_FIELDS:
            header = ('x-codex-' if key.startswith(('primary_', 'secondary_'))
                      else 'x-ratelimit-') + key.replace('_', '-')
            raw = headers.get(header)
            if raw is not None and len(raw) <= 24:
                try:
                    quota[key] = float(raw) if '.' in raw else int(raw)
                except ValueError:
                    pass
        quota = _quota(quota)
        if quota:
            with self.telemetry.lock:
                self.telemetry.quota = quota
        if 200 <= status < 300:
            content_type = headers.get_content_type()
            if content_type == 'text/event-stream':
                self.mode = 'sse'
            elif content_type == 'application/json':
                self.mode = 'json'

    def feed(self, chunk):
        if not self.mode:
            return
        self.pending += chunk
        if self.mode == 'sse':
            lines = self.pending.split(b'\n')
            self.pending = lines.pop()
            for line in lines:
                if not self.mode:
                    break
                self._line(line.removesuffix(b'\r'))
        if len(self.pending) + self.frame_bytes > self.telemetry.max_frame_bytes:
            self._stop()

    def finish(self):
        if self.mode == 'json':
            self._record(self.pending)
        self._stop()

    def _line(self, line):
        if not line:
            if self.frame:
                self._record(b'\n'.join(self.frame))
                self.frame.clear()
                self.frame_bytes = 0
        elif line.startswith(b'data:'):
            data = line[5:].removeprefix(b' ')
            self.frame_bytes += len(data) + 1
            if self.frame_bytes <= self.telemetry.max_frame_bytes:
                self.frame.append(data)
            else:
                self._stop()

    def _record(self, data):
        try:
            event = _object(json.loads(data))
        except (ValueError, RecursionError):
            return
        if self.mode == 'sse':
            kind = event.get('type')
            if kind not in ('response.completed', 'response.incomplete', 'response.failed'):
                return
            record = _object(event.get('response'))
            completed = kind == 'response.completed' and record.get('status') in (None, 'completed')
        else:
            record = event
            status = record.get('status')
            completed = (status == 'completed' or (self.path == '/responses/compact'
                         and record.get('object') == 'response.compaction'))
            if not completed and status not in ('incomplete', 'failed'):
                return
        response_id = record.get('id')
        if isinstance(response_id, str) and response_id:
            with self.telemetry.lock:
                self.result = (response_id, _usage(record), completed)
            self._stop()

    def _stop(self):
        self.mode = None
        self.pending = b''
        self.frame.clear()
        self.frame_bytes = 0
