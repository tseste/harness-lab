"""Replays of the measurement-to-analysis boundary, without inference."""
import json
from pathlib import Path
import tempfile
import unittest

from harness_lab import analysis, native, native_codex
from harness_lab.codex_telemetry import read_usage as codex_usage
from harness_lab.opencode_telemetry import read_usage as opencode_usage
from harness_lab.evaluation import record_attempt
from harness_lab.reporting import build_report, public_attempt


def attempts(task, arm, states):
    rows = []
    for n, state in enumerate(states, 1):
        passed = state == "P"
        trial = f"trial-{n:03d}"
        row = dict(task=task, trial=trial, arm=arm, profile="clean", isolation="verified",
                   attempt_id=f"run/{task}-{arm}-{trial}", status={"P": "passed", "F": "failed", "E": "error"}[state],
                   observed={}, tokens=10, failed_checks=[] if passed else ["f2p:test_x"],
                   tests={"f2p": {"passed": int(passed), "total": 1}, "p2p": {"passed": 1, "total": 1}},
                   skill_exposure={"name": "probe", "status": "missing", "matches": [], "invocation": "unknown"})
        if arm == "candidate":
            row["skill_exposure"].update(status="available", matches=[{"sha256": "a" * 64}])
        if state == "E":
            row.update(tests=None, failed_checks=None)
        rows.append(row)
    return rows


class ComparisonTests(unittest.TestCase):
    def report(self, *cases):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "report.md"
            results, rows = [], []
            for name, left, right in cases:
                arms = {"baseline": attempts(name, "baseline", left), "candidate": attempts(name, "candidate", right)}
                if name == "unverified":
                    arms["candidate"][0]["skill_exposure"]["status"] = "unknown"
                    arms["candidate"][0]["isolation"] = "exploratory"
                results.append((dict(name=name, inputs={}, grading={}, provenance=None), arms))
                rows.extend(arms["baseline"] + arms["candidate"])
            _, records = native.write_report(
                path, dict(agent_version="1", model="fixture", backend="native", timeout_seconds=5, profile="clean"),
                "probe", results, rows, native_codex, change_record={"type": "skill"}, change_type="skill")
            data = json.loads(records.read_text())
            return data, path.read_text(), analysis.render(data)

    def test_correctness_is_invariant_to_repeat_permutations(self):
        for candidate in ("FPP", "PPF", "PFP"):
            data, markdown, findings = self.report(("catalog", "PFF", candidate))
            self.assertEqual(data["measurement"]["paired"]["regressions"], [])
            self.assertEqual(data["measurement"]["paired"]["improvements"], ["catalog"])
            self.assertIn("Task improvements · `catalog`", markdown)
            self.assertIn("1/3 → 2/3", findings)
            self.assertNotIn("regressed", findings)
        data, _, findings = self.report(("catalog", "PF", "FP"))
        self.assertEqual(data["measurement"]["paired"]["regressions"], [])
        self.assertEqual(data["measurement"]["paired"]["improvements"], [])
        self.assertIn("1/2 → 1/2", findings)

    def test_failure_does_not_disqualify_an_independent_task(self):
        for other in (("infra", "P", "E"), ("unverified", "P", "F")):
            data, markdown, findings = self.report(("valid", "P", "F"), other)
            self.assertIsNone(data["measurement"]["paired"])
            self.assertEqual(set(data["measurement"]["task_pairs"]), {"valid"})
            self.assertIn("Task regressions · `valid` (1/2", markdown)
            self.assertIn("`valid`", findings)
            self.assertIn("1/1 → 0/1", findings)
            self.assertIn(f"`{other[0]}` has no qualified", findings)
            self.assertNotIn("Comparable overall", findings)
            data["attempts"][0]["isolation"] = "exploratory"
            with self.assertRaises(ValueError):
                analysis.render(data)

    def test_partial_check_ids_cannot_establish_a_check_swap(self):
        rows = attempts("catalog", "baseline", "F") + attempts("catalog", "candidate", "F")
        rows[1].update(failed_checks=["f2p:test_y"], coverage={"failed_checks": "partial"})
        data = {"schema": 1, "attempts": rows, "measurement": build_report(rows, comparable=True)}
        self.assertEqual(data["measurement"]["paired"]["regressions"], [])
        self.assertEqual(data["measurement"]["paired"]["improvements"], [])
        self.assertNotIn("f2p:test_y", analysis.render(data).split("## `catalog`")[0])

    def test_mixed_checks_and_legacy_pairing(self):
        rows = attempts("catalog", "baseline", "F") + attempts("catalog", "candidate", "F")
        rows[1]["failed_checks"] = ["f2p:test_y"]
        data = {"schema": 1, "attempts": rows, "measurement": build_report(rows, comparable=True)}
        report = analysis.render(data)
        self.assertIn("f2p:test_x", report.split("## `catalog`")[0])
        self.assertIn("f2p:test_y", report.split("## `catalog`")[0])
        rows = attempts("catalog", "baseline", "PF") + attempts("catalog", "candidate", "FP")
        data = {"schema": 1, "attempts": rows, "measurement": build_report(rows, comparable=True)}
        saved = data["measurement"]["paired"]
        for scope in (saved, saved["tasks"]["catalog"]):
            scope.pop("improvements")
            scope["regressions"] = ["catalog"]
        self.assertIn("1/2 → 1/2", analysis.render(data))
        saved["pairs"] = 1
        with self.assertRaises(ValueError):
            analysis.render(data)


def codex_events(actions):
    yield {"type": "turn.started"}
    for i, action in enumerate(actions):
        item = {"type": "file_change", "status": "completed", "id": str(i)}
        if action != "edit":
            item.update(type="command_execution", command="/bin/bash -lc 'python -m pytest PRIVATE'",
                        exit_code=int(action == "test_failed"))
        yield {"type": "item.completed", "item": item}
    yield {"type": "turn.completed"}


def opencode_events(actions):
    yield {"type": "step_start", "part": {"type": "step-start"}}
    for i, action in enumerate(actions):
        state = {"status": "completed", "input": {"command": "npm test PRIVATE"},
                 "metadata": {"exit": int(action == "test_failed")}}
        yield {"type": "tool_use", "part": {"type": "tool", "callID": str(i),
               "tool": "edit" if action == "edit" else "bash", "state": state}}
    yield {"type": "step_finish", "part": {"type": "step-finish", "reason": "stop"}}


class BehaviorTests(unittest.TestCase):
    def collect(self, reader, events):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "events.jsonl"
            p.write_text("".join(json.dumps(e) + "\n" for e in events))
            usage = reader(p)
        row = attempts("catalog", "baseline", "F")[0]
        row.update(usage, grading_seconds=0.1)
        for key in ("quota", "files_touched", "lines_added", "lines_deleted", "binary_files",
                    "agent_seconds", "tokens", "grading_seconds", "trial_seconds"):
            row.setdefault(key, None)
        record_attempt(row, "run", "id", None, 1)
        record = public_attempt(row)
        self.assertNotIn("PRIVATE", json.dumps(record))
        return record

    def findings(self, row):
        return analysis.render({"schema": 1, "attempts": [row], "measurement": build_report([row], comparable=False)})

    def test_action_order_changes_the_finding_without_recording_arguments(self):
        for reader, fixture in [(codex_usage, codex_events), (opencode_usage, opencode_events)]:
            with self.subTest(reader=reader):
                late = self.collect(reader, fixture(["test_passed", "edit"]))
                early = self.collect(reader, fixture(["edit", "test_passed"]))
                self.assertIn("no recognized test after", self.findings(late))
                self.assertNotIn("no recognized test after", self.findings(early))
                self.assertNotIn("PRIVATE", self.findings(early))
                failures = self.collect(reader, fixture(["edit", "test_failed", "test_failed"]))
                self.assertIn("Repeated failing test commands", self.findings(failures))
                failures["trace"]["actions"] = ["PRIVATE"]
                self.assertNotIn("PRIVATE", self.findings(failures))
                self.assertNotIn("actions", public_attempt(failures)["trace"])

    def test_unfinished_steps_cannot_support_negative_findings(self):
        for reader, fixture in [(codex_usage, codex_events), (opencode_usage, opencode_events)]:
            row = self.collect(reader, list(fixture(["edit"]))[:-1])
            self.assertEqual(row["coverage"]["trace"], "partial")
            self.assertNotIn("no recognized test after", self.findings(row))

    def test_recurring_findings_never_pool_arms_or_infer_events_from_counts(self):
        rows = []
        for i, (task, arm) in enumerate([("one", "baseline"), ("two", "baseline"), ("one", "candidate")]):
            row = self.collect(codex_usage, codex_events(["edit"]))
            row.update(task=task, arm=arm, attempt_id=f"run/{i}")
            rows.append(row)
        data = {"schema": 1, "attempts": rows, "measurement": build_report(rows, comparable=False)}
        out = analysis.render(data)
        self.assertIn("Patterns across tasks · baseline", out)
        self.assertNotIn("Patterns across tasks · candidate", out)
        rows[0]["trace"].pop("actions")
        self.assertNotIn("Patterns across tasks", analysis.render(data))

    def test_command_detection_rejects_mentions_and_compound_commands(self):
        from harness_lab.trace_actions import command_action
        for command in ("echo pytest", "pytest | tee out", "pytest && false", "pytest '", None):
            self.assertEqual(command_action(command, 1), "other")
        self.assertEqual(command_action("uv run python -m unittest", None), "test_unknown")
        self.assertEqual(command_action("go test ./...", 1), "test_failed")

    def test_truncation_and_duplicate_receipts(self):
        events = list(codex_events(["test_failed"]))
        row = self.collect(codex_usage, events[:-1] + events[1:])
        self.assertNotIn("Repeated failing test commands", self.findings(row))
        row = self.collect(opencode_usage, opencode_events(["edit"] * 300 + ["test_passed"]))
        self.assertEqual(row["coverage"]["trace"], "partial")
        self.assertNotIn("no recognized test after", self.findings(row))
