import json
import unittest
from unittest.mock import patch
from types import SimpleNamespace
import tempfile

from ai_factory.controller import Controller
from ai_factory.config import Config
from ai_factory.recovery_config import RecoveryConfig
from ai_factory.store import Store
from ai_factory.web_search import MAX_RESPONSE_BYTES, search


class Response:
    status = 200

    def __init__(self, body, headers=None):
        self.body = body
        self.headers = headers or {
            "Content-Type": "application/json",
            "Content-Encoding": "identity",
        }

    def getheader(self, key, default=""):
        return self.headers.get(key, default)

    def read(self, size):
        return self.body[:size]


class Connection:
    def __init__(self, host, address, response):
        self.host = host
        self.address = address
        self.response = response
        self.closed = False
        self.request_args = None

    def request(self, *args, **kwargs):
        self.request_args = (args, kwargs)

    def getresponse(self):
        return self.response

    def close(self):
        self.closed = True


class WebSearchTests(unittest.TestCase):
    def test_search_is_disabled_by_default_and_flag_is_strict(self):
        self.assertFalse(Config().web_search_enabled)
        with self.assertRaisesRegex(ValueError, "invalid_web_search_enabled"):
            Config(web_search_enabled=1)

    def run_search(self, response):
        connection = Connection("en.wikipedia.org", "93.184.216.34", response)
        with patch("ai_factory.web_search.socket.getaddrinfo", return_value=[
            (2, 1, 6, "", ("93.184.216.34", 443)),
        ]), patch("ai_factory.web_search.PinnedHTTPS", return_value=connection):
            result = search("bounded query")
        return result, connection

    def test_fixed_host_and_bounded_result_count(self):
        body = json.dumps({"query": {"search": [
            {"title": "A page"}, {"title": "Another page"},
        ]}}).encode()
        result, connection = self.run_search(Response(body))
        self.assertEqual(len(result), 2)
        self.assertEqual(result[0]["url"], "https://en.wikipedia.org/wiki/A_page")
        self.assertIn("untrusted", result[0]["excerpt"])
        self.assertEqual(connection.host, "en.wikipedia.org")
        self.assertTrue(connection.closed)

    def test_query_and_response_bounds(self):
        with self.assertRaisesRegex(ValueError, "invalid_search_query"):
            search("x" * 513)
        response = Response(b"x" * (MAX_RESPONSE_BYTES + 1))
        with self.assertRaisesRegex(ValueError, "search_response_too_large"):
            self.run_search(response)

    def test_nonpublic_dns_result_is_rejected_before_connect(self):
        with patch("ai_factory.web_search.socket.getaddrinfo", return_value=[
            (2, 1, 6, "", ("127.0.0.1", 443)),
        ]), patch("ai_factory.web_search.PinnedHTTPS") as connection:
            with self.assertRaisesRegex(ValueError, "nonpublic_search_address"):
                search("test")
        connection.assert_not_called()

    def test_bad_content_type_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "search_content_type_denied"):
            self.run_search(Response(b"{}", {"Content-Type": "text/html"}))

    def test_controller_search_is_opt_in_and_live_only(self):
        with tempfile.TemporaryDirectory() as root:
            store = Store(root)
            store.project("demo", "Owner goal")
            planner = SimpleNamespace(decide=lambda prompt: {"action": "none"})
            runner = SimpleNamespace(stopping=None)
            live = SimpleNamespace(
                mode="orimise", web_search_enabled=True,
                research_interval_seconds=60, max_attempts=2,
                recovery=RecoveryConfig(),
            )
            controller = Controller(live, store, planner, runner)
            with patch("ai_factory.web_search.search", return_value=[{
                "url": "https://en.wikipedia.org/wiki/Example",
                "title": "Example", "excerpt": "untrusted",
            }]) as search_mock, patch("ai_factory.research.collect", return_value=[]):
                self.assertTrue(controller.discover())
            search_mock.assert_called_once_with("Owner goal")

            live.web_search_enabled = False
            with store.tx() as connection:
                connection.execute("UPDATE projects SET next_research=0")
            with patch("ai_factory.web_search.search") as search_mock, patch(
                "ai_factory.research.collect", return_value=[]
            ):
                self.assertTrue(controller.discover())
            search_mock.assert_not_called()

            store2 = Store(tempfile.mkdtemp())
            self.addCleanup(lambda: __import__("shutil").rmtree(store2.root, ignore_errors=True))
            store2.project("demo", "Owner goal")
            mock = SimpleNamespace(
                mode="mock", web_search_enabled=True,
                research_interval_seconds=60, max_attempts=2,
                recovery=RecoveryConfig(),
            )
            controller = Controller(mock, store2, planner, runner)
            with patch("ai_factory.web_search.search") as search_mock:
                self.assertTrue(controller.discover())
            search_mock.assert_not_called()


if __name__ == "__main__":
    unittest.main()
