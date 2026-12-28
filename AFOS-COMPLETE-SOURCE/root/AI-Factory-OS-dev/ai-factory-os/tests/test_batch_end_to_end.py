import json
import unittest

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import test_batch_bridge as fixtures

from ai_factory.batch_coordinator import BatchCoordinator
from ai_factory.batch_provider import BatchProvider
from ai_factory.batch_startup import recover_batch_startup
from ai_factory.controller import worker_lock
from ai_factory.patch_verifier import IndependentPatchVerifier
from ai_factory.workspace import inventory


class BatchEndToEndTests(unittest.TestCase):

    def setUp(self):
        fixture = fixtures.BatchBridgeTests(
            methodName="test_real_store_commit"
        )

        self.addCleanup(fixture.doCleanups)
        fixture.setUp()

        self.f = fixture

        self.provider = Mock()
        self.provider.store = self.f.store

        self.provider.cfg = SimpleNamespace(
            model="gpt-6.3-astra",
            max_output_tokens=8192,
        )

        self.coordinator = BatchCoordinator(
            self.f.store,
            self.provider,
            self.f.manager,
        )

        self.changed = [
            name
            for name in sorted(self.f.before)
            if self.f.before[name] != self.f.after[name]
        ]

        self.assertEqual(
            len(self.changed),
            2,
        )

        self.locations = {
            name: {"lines": [1]}
            for name in self.changed
        }

        self.patches = [
            {
                "path": name,
                "before_sha256": self.f.before[name],
                "edits": [
                    {
                        "old": (
                            self.f.work / name
                        ).read_text(),
                        "new": (
                            self.f.candidate / name
                        ).read_text(),
                    }
                ],
            }
            for name in self.changed
        ]

        self.provider.send.return_value = (
            self.response(self.patches)
        )

    @staticmethod
    def response(patches):
        return {
            "status": "completed",
            "output": [
                {
                    "type": "message",
                    "role": "assistant",
                    "content": [
                        {
                            "type": "output_text",
                            "text": json.dumps({
                                "patches": patches
                            }),
                        }
                    ],
                }
            ],
        }

    def run_repair(self, **overrides):
        options = {
            "task_id": self.f.task,
            "project_id": self.f.project,
            "session_id": self.f.session,
            "checkpoint": self.f.before_digest,
            "scope": self.f.scope,
            "locations": self.locations,
            "objective": "Correct both source values.",
            "expected_tests": (
                self.f.record["expected_tests"]
            ),
            "source_export_authorized": True,
        }

        options.update(overrides)

        with worker_lock(self.f.store.root):
            with patch(
                "ai_factory.batch_provider.budget_available",
                return_value=True,
            ):
                return self.coordinator.run(
                    **options
                )

    def assert_original(self):
        self.assertEqual(
            inventory(self.f.work),
            self.f.before,
        )

        self.assertEqual(
            self.f.ledger(),
            [],
        )

    def test_complete_two_file_repair(self):
        result = self.run_repair()

        self.assertEqual(
            result["status"],
            "committed",
        )

        self.assertFalse(
            result["task_completed"]
        )

        self.assertFalse(
            result["fallback_allowed"]
        )

        self.assertEqual(
            inventory(self.f.work),
            self.f.after,
        )

        self.assertEqual(
            self.f.state(),
            "committed",
        )

        self.provider.send.assert_called_once()

        call = self.provider.send.call_args

        self.assertEqual(
            call.kwargs["purpose"],
            "direct_patch",
        )

        body = call.args[0]

        self.assertEqual(
            body["reasoning"]["effort"],
            "high",
        )

        self.assertFalse(body["store"])
        self.assertFalse(body["stream"])

        self.assertEqual(
            self.f.ledger(),
            [],
        )

    def test_independent_final_verification(self):
        result = self.run_repair()

        self.assertEqual(
            result["status"],
            "committed",
        )

        count = self.f.record["expected_tests"]

        verifier = IndependentPatchVerifier(
            expected_tests=count,
            may_continue=lambda: True,
        )

        ok, evidence = verifier(self.f.work)

        self.assertTrue(ok)

        self.assertEqual(
            evidence,
            f"unittest_passed={count}",
        )

    def test_protected_tests_unchanged(self):
        self.run_repair()

        current = inventory(self.f.work)

        for name, digest in self.f.before.items():
            if name.startswith("tests/"):
                self.assertEqual(
                    current[name],
                    digest,
                )

    def test_invalid_anchor_rejected(self):
        self.patches[0]["edits"][0]["old"] = (
            "nonexistent_anchor"
        )

        self.provider.send.return_value = (
            self.response(self.patches)
        )

        with self.assertRaises(ValueError):
            self.run_repair()

        self.assert_original()

        self.provider.send.assert_called_once()

    def test_stale_digest_rejected(self):
        self.patches[0]["before_sha256"] = (
            "f" * 64
        )

        self.provider.send.return_value = (
            self.response(self.patches)
        )

        with self.assertRaises(ValueError):
            self.run_repair()

        self.assert_original()

    def test_candidate_failure_preserves_original(self):
        self.patches[0]["edits"][0]["new"] = (
            self.patches[0]["edits"][0]["old"]
            + "\nraise RuntimeError('candidate failure')\n"
        )

        self.provider.send.return_value = (
            self.response(self.patches)
        )

        result = self.run_repair()

        self.assertEqual(
            result["status"],
            "rejected",
        )

        self.assertFalse(
            result["fallback_allowed"]
        )

        self.assert_original()

    def test_no_automatic_retry(self):
        self.provider.send.return_value = {
            "status": "incomplete",
        }

        with self.assertRaises(ValueError):
            self.run_repair()

        with self.assertRaises(ValueError):
            self.run_repair()

        self.provider.send.assert_called_once()

        self.assert_original()

    def test_export_denied_before_provider(self):
        with self.assertRaises(ValueError):
            self.run_repair(
                source_export_authorized=False
            )

        self.provider.send.assert_not_called()

        self.assert_original()

    def test_wrong_checkpoint_denied(self):
        with self.assertRaises(ValueError):
            self.run_repair(
                checkpoint="f" * 64
            )

        self.provider.send.assert_not_called()

        self.assert_original()

    def test_budget_denied(self):
        with patch.object(
            BatchProvider,
            "can_propose",
            return_value=False,
        ):
            with self.assertRaises(ValueError):
                self.run_repair()

        self.provider.send.assert_not_called()

        self.assert_original()

    def test_stop_after_provider_response(self):
        def stop_after_response(*args, **kwargs):
            with self.f.store.tx() as conn:
                self.f.store.put(
                    conn,
                    "paused",
                    "1",
                )

            return self.response(
                self.patches
            )

        self.provider.send.side_effect = (
            stop_after_response
        )

        with self.assertRaises(ValueError):
            self.run_repair()

        self.assert_original()

        self.provider.send.assert_called_once()

    def test_startup_after_commit(self):
        result = self.run_repair()

        self.assertEqual(
            result["status"],
            "committed",
        )

        with worker_lock(self.f.store.root):
            recovery = recover_batch_startup(
                self.f.store,
                self.f.manager,
            )

        self.assertEqual(
            recovery,
            [],
        )

        self.assertEqual(
            inventory(self.f.work),
            self.f.after,
        )

    def test_catalog_resolved_after_commit(self):
        self.run_repair()

        rows = self.f.store.read(
            "SELECT state FROM batch_catalog "
            "WHERE session_id=?",
            (self.f.session,),
        )

        self.assertEqual(
            len(rows),
            1,
        )

        self.assertEqual(
            rows[0]["state"],
            "resolved",
        )

    def test_sqlite_integrity(self):
        self.run_repair()

        rows = self.f.store.read(
            "PRAGMA integrity_check"
        )

        self.assertEqual(len(rows), 1)

        self.assertEqual(
            rows[0]["integrity_check"],
            "ok",
        )

    def test_candidate_cleanup(self):
        self.run_repair()

        parent = (
            Path(self.f.store.root)
            / "batch-candidates"
        )

        self.assertEqual(
            list(parent.iterdir()),
            [],
        )
