import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_factory.config import Config
from ai_factory.cli import cli_parser, main
from ai_factory.telegram_commands import menu, help_pages
from ai_factory.telegram_service import telegram_lock


class TelegramIndependentTests(unittest.TestCase):
    def test_default_legacy_mode(self):
        self.assertFalse(Config().telegram_independent)

    def test_independent_config(self):
        cfg = Config(
            telegram_independent=True,
            telegram_token_file="/test/token",
            owner_id=123,
        )
        self.assertTrue(cfg.telegram_independent)

    def test_invalid_flag(self):
        with self.assertRaises(ValueError):
            Config(telegram_independent=1)

    def test_missing_credentials(self):
        with self.assertRaises(ValueError):
            Config(telegram_independent=True)

    def test_missing_owner(self):
        with self.assertRaises(ValueError):
            Config(
                telegram_independent=True,
                telegram_token_file="/test/token",
            )

    def test_config_load(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            path.write_text(
                '[telegram]\n'
                'telegram_independent=true\n'
                'token_file="/test/token"\n'
                'owner_id=123\n'
            )
            self.assertTrue(
                Config.load(path).telegram_independent
            )

    def test_cli_parser(self):
        args = cli_parser().parse_args(
            ["telegram-service"]
        )
        self.assertEqual(args.cmd, "telegram-service")

    def test_cli_root_denied(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch(
                "ai_factory.cli.os.geteuid",
                return_value=0,
            ):
                with patch("ai_factory.cli.Store") as store:
                    with patch("builtins.print") as output:
                        result = main([
                            "--state", tmp,
                            "telegram-service",
                        ])

                    store.assert_not_called()
                    output.assert_called_once_with(
                        "ERROR:", "ValueError",
                        "root_execution_denied",
                    )

            self.assertEqual(result, 1)

    def test_menu_alerts(self):
        names = {r["command"] for r in menu()}
        self.assertIn("alerts", names)

    def test_menu_api_check(self):
        names = {r["command"] for r in menu()}
        self.assertIn("api_check", names)

    def test_menu_notifications(self):
        names = {r["command"] for r in menu()}
        self.assertIn("notifications", names)

    def test_menu_report(self):
        names = {r["command"] for r in menu()}
        self.assertIn("report", names)

    def test_menu_unique(self):
        names = [r["command"] for r in menu()]
        self.assertEqual(len(names), len(set(names)))

    def test_help_alias(self):
        self.assertIn(
            "Gửi / hoặc /help",
            "\n".join(help_pages()),
        )

    def test_help_new_commands(self):
        text = "\n".join(help_pages())

        for command in (
            "/alerts",
            "/api_check",
            "/notifications",
            "/report",
        ):
            self.assertIn(command, text)

    def test_help_message_size(self):
        self.assertTrue(
            all(len(page) <= 500 for page in help_pages())
        )

    def test_shared_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            with telegram_lock(tmp):
                with self.assertRaises(BlockingIOError):
                    with telegram_lock(tmp):
                        pass


if __name__ == "__main__":
    unittest.main()
