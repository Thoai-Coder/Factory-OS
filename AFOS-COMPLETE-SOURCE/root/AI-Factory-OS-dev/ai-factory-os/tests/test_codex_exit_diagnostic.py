import json
import unittest

from ai_factory.runner import codex_exit_diagnostic


class CodexExitDiagnosticTests(unittest.TestCase):

    def test_error_classification(self):
        raw = (
            b'{"type":"thread.started"}\n'
            b'{"type":"turn.failed",'
            b'"error":{"message":"stream disconnected"}}\n'
        )

        report = codex_exit_diagnostic(1, raw)

        self.assertEqual(report["returncode"], 1)
        self.assertEqual(report["events"]["turn.failed"], 1)
        self.assertIn(
            "stream_disconnected",
            report["error_hints"]
        )

    def test_secrets_not_recorded(self):
        raw = (
            b'{"type":"error",'
            b'"message":"missing field PRIVATE_SECRET_123"}'
        )

        report = codex_exit_diagnostic(1, raw)

        self.assertIn("missing_field", report["error_hints"])
        self.assertNotIn(
            "PRIVATE_SECRET_123", json.dumps(report)
        )

    def test_unstructured_error(self):
        report = codex_exit_diagnostic(
            2, b"Permission denied"
        )

        self.assertEqual(report["returncode"], 2)
        self.assertIn(
            "permission_denied",
            report["error_hints"]
        )

    def test_signal_exit(self):
        report = codex_exit_diagnostic(-9, b"")

        self.assertEqual(report["returncode"], -9)
        self.assertEqual(report["captured_bytes"], 0)


if __name__ == "__main__":
    unittest.main()
