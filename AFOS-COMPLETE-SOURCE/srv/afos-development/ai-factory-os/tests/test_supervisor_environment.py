import os
import tempfile
import unittest

from unittest.mock import patch
from ai_factory.supervisor import environment


class SupervisorCredentialTests(unittest.TestCase):

    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = home.name


    def test_credential_directory_is_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.dict(
                os.environ,
                {
                    "HOME": self.home,
                    "CREDENTIALS_DIRECTORY": directory,
                    "THIRDPARTY_API_KEY": "private-test-secret",
                    "OPENAI_API_KEY": "private-test-secret"
                },
                clear=True
            ):
                env = environment()

                self.assertEqual(
                    env["CREDENTIALS_DIRECTORY"],
                    directory
                )

                self.assertNotIn("THIRDPARTY_API_KEY", env)
                self.assertNotIn("OPENAI_API_KEY", env)
                self.assertNotIn(
                    "private-test-secret",
                    str(env)
                )

    def test_relative_credential_directory_rejected(self):
        with patch.dict(
            os.environ,
            {"HOME": self.home, "CREDENTIALS_DIRECTORY": "relative-directory"},
            clear=True
        ):
            self.assertNotIn(
                "CREDENTIALS_DIRECTORY",
                environment()
            )

    def test_missing_credential_directory_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.dict(
                os.environ,
                {
                    "HOME": self.home,
                    "CREDENTIALS_DIRECTORY":
                        directory + "/missing"
                },
                clear=True
            ):
                self.assertNotIn(
                    "CREDENTIALS_DIRECTORY",
                    environment()
                )
