import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class SecretFileCase(unittest.TestCase):
    def test_systemd_credential_is_accepted_only_from_credential_directory(self):
        from ai_factory.config import read_secret
        from types import SimpleNamespace
        from unittest.mock import patch

        with tempfile.TemporaryDirectory(prefix="af-credentials-") as tmp:
            folder = Path(tmp) / "credentials"
            folder.mkdir(mode=0o700)
            secret = folder / "nghimmo.key"
            secret.write_text("test-value", encoding="utf-8")
            secret.chmod(0o440)

            actual = secret.stat()

            metadata = SimpleNamespace(
                st_mode=actual.st_mode,
                st_uid=0,
                st_size=actual.st_size
            )

            with patch.dict(os.environ, {
                "CREDENTIALS_DIRECTORY": str(folder)
            }), patch("os.geteuid", return_value=995), patch(
                "os.fstat", return_value=metadata
            ):
                self.assertEqual(
                    read_secret(secret), "test-value"
                )

                with patch.dict(os.environ, {
                    "CREDENTIALS_DIRECTORY": str(Path(tmp))
                }):
                    with self.assertRaisesRegex(
                        ValueError, "unsafe_secret_file"
                    ):
                        read_secret(secret)

                metadata.st_uid = 995

                with self.assertRaisesRegex(
                    ValueError, "unsafe_secret_file"
                ):
                    read_secret(secret)

    def test_fifo_without_writer_is_rejected_without_blocking(self):
        with tempfile.TemporaryDirectory(prefix="af-secret-") as tmp:
            fifo = Path(tmp) / "credential.fifo"
            os.mkfifo(fifo, 0o600)
            env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
            result = subprocess.run(
                [sys.executable, "-c", """
import sys
from ai_factory.config import read_secret
try:
    read_secret(sys.argv[1])
except ValueError as exc:
    print(str(exc))
else:
    sys.exit(1)
""", str(fifo)],
                env=env, capture_output=True, text=True, timeout=3,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), "unsafe_secret_file")
