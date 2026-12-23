"""Codex replay contracts. User turns and model responses have different boundaries."""
import json
from pathlib import Path
import tempfile
import unittest

from harness_lab.execution import read_usage


class TelemetryTests(unittest.TestCase):
    def replay(self, *events):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "events.jsonl"
            path.write_text("".join((e if isinstance(e, str) else json.dumps(e)) + "\n" for e in events))
            return read_usage(path)

    def test_native_tool_pairs_and_retries_do_not_imply_model_turns(self):
        def event(stage, key):
            return {"type": "item." + stage, "item": {"id": key, "type": "command_execution",
                    "command": "private text", "status": "completed"}}
        result = self.replay({"type": "turn.started"}, event("started", "a"), event("completed", "a"),
                             event("completed", "a"), event("started", "retry"), event("completed", "retry"),
                             {"type": "item.completed", "item": {"id": "m", "type": "agent_message"}},
                             {"type": "turn.completed", "usage": {"input_tokens": 25, "cached_input_tokens": 8,
                                                                 "output_tokens": 6}})
        self.assertEqual(result["tool_calls"], 2)
        self.assertIsNone(result["agent_turns"])
        self.assertEqual(result["input_tokens"], 25)
        self.assertEqual(result["cached_input_tokens"], 8)
        self.assertNotIn("private text", json.dumps(result))

    def test_missing_and_truncated_streams_are_not_zero(self):
        for events in [[], ["bad-json"], [{"type": "turn.started"}],
                       [{"type": "turn.completed", "usage": {"input_tokens": True, "output_tokens": -9}}]]:
            with self.subTest(events=events):
                result = self.replay(*events)
                for key in ("input_tokens", "output_tokens", "tool_calls", "agent_turns"):
                    self.assertIsNone(result[key])

    def test_distinct_usage_receipts_and_unknown_cost(self):
        first = {"type": "turn.completed", "turn_id": "a",
                 "usage": {"input_tokens": 15, "output_tokens": 4, "cost_usd": 0.02}}
        second = {"type": "turn.completed", "turn_id": "b",
                  "usage": {"input_tokens": 8, "output_tokens": 2}}
        result = self.replay(first, first, second)
        self.assertEqual(result["input_tokens"], 23)
        self.assertEqual(result["output_tokens"], 6)
        self.assertIsNone(result["cost_usd"])

    def test_cumulative_usage_is_not_added_to_turn_totals(self):
        usage = {"input_tokens": 13, "output_tokens": 4, "cached_input_tokens": 5}
        result = self.replay({"type": "token_count", "info": {"total_token_usage": usage}},
                             {"type": "turn.completed", "usage": usage})
        self.assertEqual(result["input_tokens"], 13)
        self.assertEqual(result["output_tokens"], 4)


class RelayTests(unittest.TestCase):
    def test_streamed_usage_receipts_and_partial_observations(self):
        from email.message import Message
        from harness_lab.codex_telemetry import ResponseTelemetry

        stream = ResponseTelemetry(4096)
        headers = Message()
        headers["Content-Type"] = "text/event-stream"
        headers["x-ratelimit-remaining-tokens"] = "67"
        for key in ("first", "first", "second"):
            observer = stream.begin("/responses")
            observer.start(200, headers)
            payload = {"type": "response.completed", "response": {
                "id": key, "status": "completed", "output": ["secret text"],
                "usage": {"input_tokens": 15, "input_tokens_details": {"cached_tokens": 5},
                          "output_tokens": 3, "cost_usd": 0.125}}}
            data = ("data: " + json.dumps(payload) + "\r\n\r\n").encode()
            for i in range(0, len(data), 13):
                observer.feed(data[i:i+13])
            observer.finish()
        native = {"quota": None, "trace": {}, "agent_turns": None, "input_tokens": 30}
        result = stream.merge(native)
        self.assertEqual(result["input_tokens"], 30)
        self.assertEqual(result["cached_input_tokens"], 10)
        self.assertEqual(result["agent_turns"], 2)
        self.assertEqual(result["cost_usd"], 0.25)
        self.assertEqual(result["quota"]["remaining_tokens"], 67)
        self.assertNotIn("secret text", json.dumps(result))
        stream.begin("/responses")
        incomplete = stream.merge(native)
        self.assertIsNone(incomplete["agent_turns"])
        self.assertIsNone(incomplete["cost_usd"])
