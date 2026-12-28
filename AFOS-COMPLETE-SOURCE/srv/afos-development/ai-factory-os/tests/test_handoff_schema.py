import json
import tempfile
import unittest

from pathlib import Path
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

from ai_factory.config import Config
from ai_factory.runner import CodexRunner, Result


class HandoffSchemaTests(unittest.TestCase):

    def test_native_worker_receives_strict_schema(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            workspace = root / "workspace"
            workspace.mkdir()

            gateway_dir = root / "gateway"
            gateway_dir.mkdir()

            runner = object.__new__(CodexRunner)

            runner.cfg = Config()
            runner.store = SimpleNamespace(root=root)
            runner.provider = None

            gateway = SimpleNamespace()

            @contextmanager
            def fake_serve(*args, **kwargs):
                yield gateway_dir, gateway

            def inspect_run(args, task, active_gateway, active_workspace):
                self.assertEqual(active_workspace, workspace)
                self.assertIn("--output-schema", args)

                index = args.index("--output-schema")

                self.assertEqual(
                    args[index + 1],
                    "/gateway/handoff-schema.json"
                )

                schema_file = gateway_dir / "handoff-schema.json"

                schema = json.loads(schema_file.read_text())

                self.assertEqual(schema["type"], "object")

                self.assertEqual(
                    schema["properties"]["action"]["enum"],
                    ["done", "continue"]
                )

                self.assertEqual(
                    set(schema["required"]),
                    {"action", "summary"}
                )

                self.assertFalse(schema["additionalProperties"])

                self.assertEqual(
                    schema_file.stat().st_mode & 0o777,
                    0o600
                )

                sandbox = args.index("--sandbox")

                self.assertEqual(
                    args[sandbox + 1],
                    "workspace-write"
                )

                return Result("ok", "done", "fixture")

            with patch(
                "ai_factory.runner.serve",
                side_effect=fake_serve
            ), patch(
                "ai_factory.runner.sandbox_args",
                return_value=[]
            ), patch.object(
                runner,
                "_native_mounts",
                return_value=[]
            ), patch.object(
                runner,
                "_run",
                side_effect=inspect_run
            ):
                result = runner.execute(
                    {"id": 1},
                    "offline-session",
                    workspace,
                    "Offline fixture"
                )

            self.assertEqual(result.reason, "ok")


if __name__ == "__main__":
    unittest.main()
