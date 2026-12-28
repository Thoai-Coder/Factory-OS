import hashlib
import json
import tempfile
import unittest

from pathlib import Path
from types import SimpleNamespace

from ai_factory.controller import Controller
from ai_factory.workspace import inventory


class ExecutionFirstPolicyTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        self.root = Path(self.tmp.name)
        candidate = self.root / "candidate"

        (candidate / "src").mkdir(parents=True)
        (candidate / "tests").mkdir()

        (candidate / "src/example.py").write_text(
            "VALUE = 1\n"
        )

        (candidate / "tests/test_existing.py").write_text(
            "import unittest\n"
        )

        self.baseline = inventory(candidate)

        self.digest = hashlib.sha256(
            "".join(
                name + chr(0) + value + chr(10)
                for name, value in self.baseline.items()
            ).encode()
        ).hexdigest()

        candidate.rename(self.root / self.digest)

        self.task = {
            "id": 1,
            "kind": "work",
            "objective": "Add a focused regression test.",
            "last_hash": self.digest
        }

        self.new_path = "tests/test_new.py"

    def policy(self, paths):
        raw = json.dumps({
            "baseline_digest": self.digest,
            "expected_tests": 2,
            "allowed_paths": paths
        })

        controller = Controller.__new__(Controller)

        controller.store = SimpleNamespace(
            setting=lambda key: raw
        )

        controller.workspace = SimpleNamespace(
            snapshots=self.root
        )

        return controller, controller._test_acceptance_policy(
            self.task
        )

    def test_authorized_new_test_accepted(self):

        _, policy = self.policy([self.new_path])

        current = dict(self.baseline)
        current[self.new_path] = "new-digest"

        self.assertTrue(
            Controller._acceptance_scope_valid(
                policy, current
            )
        )

    def test_existing_test_cannot_be_authorized(self):

        with self.assertRaises(ValueError):
            self.policy(["tests/test_existing.py"])

    def test_unauthorized_new_file_rejected(self):

        _, policy = self.policy([self.new_path])

        current = dict(self.baseline)
        current[self.new_path] = "new-digest"
        current["unexpected.py"] = "unexpected"

        self.assertFalse(
            Controller._acceptance_scope_valid(
                policy, current
            )
        )

    def test_existing_files_preserved(self):

        _, policy = self.policy([self.new_path])

        current = dict(self.baseline)
        current[self.new_path] = "new-digest"

        current["tests/test_existing.py"] = "changed"

        self.assertFalse(
            Controller._acceptance_scope_valid(
                policy, current
            )
        )

        current = dict(self.baseline)
        current[self.new_path] = "new-digest"

        del current["src/example.py"]

        self.assertFalse(
            Controller._acceptance_scope_valid(
                policy, current
            )
        )

    def test_legacy_source_policy_preserved(self):

        _, policy = self.policy(["src/example.py"])

        current = dict(self.baseline)
        current["src/example.py"] = "changed"

        self.assertTrue(
            Controller._acceptance_scope_valid(
                policy, current
            )
        )

        current[self.new_path] = "unauthorized"

        self.assertFalse(
            Controller._acceptance_scope_valid(
                policy, current
            )
        )

    def test_missing_required_test_rejected(self):

        _, policy = self.policy([self.new_path])

        self.assertFalse(
            Controller._acceptance_scope_valid(
                policy, self.baseline
            )
        )

    def test_invalid_new_paths_rejected(self):

        for path in (
            "tests/../test_escape.py",
            "tests/subdirectory/test_new.py",
            "tests/helper.py",
            "src/new.py",
            "NEXT_TASK.md"
        ):
            with self.subTest(path=path):
                with self.assertRaises(ValueError):
                    self.policy([path])

    def test_prompt_authorizes_only_named_new_test(self):

        controller, policy = self.policy(
            [self.new_path]
        )

        prompt = controller._prompt(
            self.task,
            {"goal": "Strengthen regression coverage."},
            self.root,
            "",
            policy=policy
        )

        self.assertIn(self.new_path, prompt)

        self.assertIn(
            "Create the explicitly authorized new test files",
            prompt
        )

        self.assertIn(
            "Existing test files must remain byte-for-byte unchanged",
            prompt
        )


if __name__ == "__main__":
    unittest.main()
