import tempfile
import unittest

from pathlib import Path

from ai_factory.localized_patch import sha256
from ai_factory.multi_patch import (
    prepare_batch,
    verify_batch_candidate,
)
from ai_factory.patch_scope import build_repair_scope
from ai_factory.patch_verifier import IndependentPatchVerifier
from ai_factory.workspace import inventory


class MultiPatchTests(unittest.TestCase):

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)

        root = Path(temp.name)

        self.work = root / "work"
        self.parent = root / "candidates"

        self.work.mkdir()
        self.parent.mkdir(mode=0o700)

        (self.work / "src").mkdir()
        (self.work / "tests").mkdir()

        self.source = "src/value.py"
        self.original_test = "tests/test_original.py"
        self.new_test = "tests/test_new.py"

        (self.work / self.source).write_text(
            "value = 1\n"
        )

        (self.work / self.original_test).write_text(
            "import unittest\n"
            "class Original(unittest.TestCase):\n"
            "    def test_original(self):\n"
            "        self.assertEqual(1 + 1, 2)\n"
        )

        self.baseline = inventory(self.work)

        (self.work / self.new_test).write_text(
            "import unittest\n"
            "from src.value import value\n"
            "class New(unittest.TestCase):\n"
            "    def test_value(self):\n"
            "        self.assertEqual(value, 3)\n"
        )

        self.current = inventory(self.work)

        self.scope = build_repair_scope(
            trusted_baseline=self.baseline,
            current_inventory=self.current,
            protected_tests={
                self.original_test:
                    self.baseline[self.original_test]
            },
            allowed_paths={
                self.source, self.new_test
            },
            authorized_new_tests={self.new_test},
        )

        self.contexts = {}

        for path in (self.source, self.new_test):
            raw = (self.work / path).read_bytes()
            text = raw.decode("utf-8")

            self.contexts[path] = {
                "path": path,
                "before_sha256": sha256(raw),
                "fragments": [{
                    "start": 1,
                    "end": len(text.splitlines()),
                    "source": text,
                    "fragment_sha256": sha256(raw),
                }],
            }

        self.proposals = [
            self.proposal(
                self.source,
                "value = 1",
                "value = 2",
            ),
            self.proposal(
                self.new_test,
                "assertEqual(value, 3)",
                "assertEqual(value, 2)",
            ),
        ]

    def proposal(self, path, old, new):
        return {
            "path": path,
            "before_sha256": self.current[path],
            "edits": [{"old": old, "new": new}],
        }

    def prepare(self):
        return prepare_batch(
            self.work,
            self.proposals,
            scope=self.scope,
            contexts=self.contexts,
        )

    def verify(self, **options):
        defaults = {
            "scope": self.scope,
            "contexts": self.contexts,
            "candidate_parent": self.parent,
            "verifier": IndependentPatchVerifier(
                expected_tests=2,
                may_continue=lambda: True,
            ),
            "may_continue": lambda: True,
            "expected_tests": 2,
        }

        defaults.update(options)

        return verify_batch_candidate(
            self.work,
            self.proposals,
            **defaults,
        )

    def assert_original(self):
        self.assertEqual(
            inventory(self.work),
            self.current,
        )

    def test_prepare_multiple_files(self):
        result = self.prepare()

        self.assertEqual(
            result["changed_paths"],
            {self.source, self.new_test},
        )

        self.assert_original()

    def test_prepare_no_execution(self):
        self.assertIs(
            self.prepare()["execution_authorized"],
            False,
        )

    def test_duplicate_path_denied(self):
        self.proposals.append(self.proposals[0])

        with self.assertRaises(ValueError):
            self.prepare()

    def test_protected_test_denied(self):
        self.proposals.append(self.proposal(
            self.original_test,
            "1 + 1",
            "1 + 2",
        ))

        with self.assertRaises(ValueError):
            self.prepare()

    def test_missing_context_denied(self):
        del self.contexts[self.new_test]

        with self.assertRaises(ValueError):
            self.prepare()

    def test_invalid_second_file_denied(self):
        self.proposals[1]["edits"][0]["new"] = "("

        with self.assertRaises(ValueError):
            self.prepare()

        self.assert_original()

    def test_real_verification(self):
        result = self.verify()

        self.assertEqual(result["status"], "verified")
        self.assertEqual(
            result["evidence"], "unittest_passed=2"
        )
        self.assertFalse(result["promoted"])
        self.assert_original()

        candidate = Path(result["candidate"])

        self.assertEqual(
            inventory(candidate),
            result["inventory"],
        )

    def test_failed_verification_cleanup(self):
        self.proposals[1]["edits"][0]["new"] = (
            "assertEqual(value, 9)"
        )

        result = self.verify()

        self.assertEqual(result["status"], "rejected")
        self.assertEqual(list(self.parent.iterdir()), [])
        self.assert_original()

    def test_wrong_evidence_rejected(self):
        result = self.verify(
            verifier=lambda path: (
                True, "unittest_passed=999"
            )
        )

        self.assertEqual(result["status"], "rejected")
        self.assertEqual(list(self.parent.iterdir()), [])
        self.assert_original()

    def test_stop_before_execution(self):
        with self.assertRaises(ValueError):
            self.verify(may_continue=lambda: False)

        self.assertEqual(list(self.parent.iterdir()), [])
        self.assert_original()

    def test_verifier_mutation_rejected(self):
        def mutate(path):
            (path / self.source).write_text(
                "value = 999\n"
            )
            return True, "unittest_passed=2"

        with self.assertRaises(RuntimeError):
            self.verify(verifier=mutate)

        self.assertEqual(list(self.parent.iterdir()), [])
        self.assert_original()

    def test_verifier_exception_cleanup(self):
        def fail(path):
            raise RuntimeError("fixture_failure")

        with self.assertRaises(RuntimeError):
            self.verify(verifier=fail)

        self.assertEqual(list(self.parent.iterdir()), [])
        self.assert_original()
