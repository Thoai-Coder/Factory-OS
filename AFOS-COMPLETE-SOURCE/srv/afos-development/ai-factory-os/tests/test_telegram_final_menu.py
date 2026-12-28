import re
import unittest

from ai_factory.telegram_commands import (
    menu,
    help_pages,
)


class FinalMenuTests(unittest.TestCase):

    def test_retry_registered(self):
        self.assertIn(
            "retry", {x["command"] for x in menu()}
        )

    def test_resolve_registered(self):
        self.assertIn(
            "resolve", {x["command"] for x in menu()}
        )

    def test_no_duplicate_commands(self):
        names = [x["command"] for x in menu()]
        self.assertEqual(len(names), len(set(names)))

    def test_valid_command_names(self):
        for item in menu():
            self.assertIsNotNone(
                re.fullmatch(
                    r"[a-z0-9_]{1,32}",
                    item["command"],
                )
            )

    def test_valid_descriptions(self):
        for item in menu():
            self.assertTrue(
                1 <= len(item["description"]) <= 256
            )

    def test_all_menu_commands_documented(self):
        help_text = "\n".join(help_pages())

        for item in menu():
            self.assertIn(
                "/" + item["command"], help_text
            )

    def test_help_pages_bounded(self):
        pages = help_pages()
        self.assertEqual(len(pages), 3)

        for page in pages:
            self.assertLessEqual(len(page), 500)
            self.assertNotIn(r"\n", page)

    def test_secret_warning(self):
        self.assertIn(
            "Không gửi API key",
            "\n".join(help_pages()),
        )

    def test_retry_is_conditional(self):
        self.assertIn(
            "/retry ID - Chạy lại nếu đủ điều kiện",
            "\n".join(help_pages()),
        )

    def test_emergency_stop_documented(self):
        self.assertIn(
            "/stopall", "\n".join(help_pages())
        )


if __name__ == "__main__":
    unittest.main()
