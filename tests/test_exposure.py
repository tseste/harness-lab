"""Skill-effect claims depend on observed availability, not setup receipts."""
import hashlib
from pathlib import Path
import tempfile
import unittest

from harness_lab.exposure import skill_exposure, comparison_warning


class ExposureTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.workspace = Path(tmp.name)
        self.skill = self.workspace / ".agents/skills/check/SKILL.md"
        self.skill.parent.mkdir(parents=True)
        self.skill.write_text("---\nname: check\ndescription: Check output.\n---\nRun checks.")
        self.digest = hashlib.sha256(self.skill.read_bytes()).hexdigest()
        self.entry = dict(name="check", path=str(self.skill), scope="repo", enabled=True)

    def exposure(self, entries, prompt=("check",)):
        return skill_exposure("check", self.digest, entries, prompt, self.workspace)

    def warning(self, baseline, candidate, isolation="verified"):
        def row(exposure):
            return {"isolation": isolation, "skill_exposure": exposure}
        return comparison_warning([row(baseline)], [row(candidate)])

    def test_available_is_distinct_from_invoked(self):
        found = self.exposure([self.entry])
        self.assertEqual(found["name"], "check")
        self.assertEqual(found["status"], "available")
        self.assertEqual(found["matches"][0]["sha256"], self.digest)
        self.assertEqual(found["invocation"], "unknown")
        missing = self.exposure([], ())
        self.assertEqual(missing["status"], "missing")
        self.assertFalse(self.warning(missing, found))
        self.assertTrue(self.warning(found, found))
        self.assertTrue(self.warning(missing, found, isolation="exploratory"))

    def test_incomplete_or_ambiguous_evidence(self):
        missing = self.exposure([], ())
        for entries, prompt, status in (
            (None, None, "unknown"), ([], (), "missing"),
            ([dict(self.entry, enabled=False)], (), "missing"),
            ([self.entry, dict(self.entry, scope="user")], ("check",), "duplicate"),
            ([self.entry], (), "not_in_prompt"),
        ):
            with self.subTest(status=status):
                observed = self.exposure(entries, prompt)
                self.assertEqual(observed["status"], status)
                self.assertTrue(self.warning(missing, observed))
        self.skill.write_text("different content")
        mismatch = self.exposure([self.entry])
        self.assertEqual(mismatch["status"], "mismatch")
        self.assertTrue(self.warning(missing, mismatch))

    def test_change_must_be_consistent_across_repeats(self):
        def row(value):
            return {"isolation": "verified", "profile": "everyday", "skill_exposure": value}
        new = row(self.exposure([self.entry]))
        absent = row(self.exposure([], ()))
        self.skill.write_text("previous skill")
        old = row(skill_exposure("check", None, [self.entry], ("check",), self.workspace))
        self.assertFalse(comparison_warning([old], [new]))
        self.assertTrue(comparison_warning([old, absent], [new, new]))
        self.assertTrue(comparison_warning([absent, absent], [new, old]))
        self.assertTrue(comparison_warning([absent], [{**new, "profile": "clean"}]))

    def test_untrusted_or_unresolvable_registry_paths_are_unknown(self):
        for path in (self.workspace / "../other/SKILL.md", Path(__file__).resolve()):
            with self.subTest(path=path):
                observed = self.exposure([dict(self.entry, path=str(path))])
                self.assertEqual(observed["status"], "unknown")
                self.assertIsNone(observed["matches"][0]["sha256"])
