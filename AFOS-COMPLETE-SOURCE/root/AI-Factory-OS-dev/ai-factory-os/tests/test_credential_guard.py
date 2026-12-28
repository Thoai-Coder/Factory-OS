import json
import unittest

from ai_factory.credential_guard import (
    contains_credential,
    safe_credential_payload,
)


class CredentialGuardTests(unittest.TestCase):

    OLD = "synthetic-old-credential-12345"
    NEW = "synthetic-new-credential-67890"

    def wire(self, body):
        return json.dumps(body).encode()

    def test_normal_payload(self):
        self.assertTrue(safe_credential_payload(
            self.wire({"input": "normal task"}),
            self.OLD, self.NEW,
        ))

    def test_current_credential(self):
        self.assertFalse(safe_credential_payload(
            self.wire({"input": self.NEW}),
            self.NEW,
        ))

    def test_previous_credential(self):
        self.assertFalse(safe_credential_payload(
            self.wire({"input": self.OLD}),
            self.NEW, self.OLD,
        ))

    def test_nested_credential(self):
        self.assertFalse(safe_credential_payload(
            self.wire({
                "input": [{"content": self.NEW}]
            }),
            self.NEW,
        ))

    def test_credential_in_key(self):
        self.assertFalse(safe_credential_payload(
            self.wire({self.NEW: "value"}),
            self.NEW,
        ))

    def test_embedded_credential(self):
        self.assertFalse(safe_credential_payload(
            self.wire({
                "input": "prefix " + self.NEW + " suffix"
            }),
            self.NEW,
        ))

    def test_escaped_credential(self):
        key = 'synthetic"credential\\value'
        self.assertFalse(safe_credential_payload(
            self.wire({"input": key}),
            key,
        ))

    def test_unicode_credential(self):
        key = "synthetic-\u754c-credential"
        self.assertFalse(safe_credential_payload(
            self.wire({"input": key}),
            key,
        ))

    def test_invalid_json(self):
        self.assertFalse(safe_credential_payload(
            b"{invalid", self.NEW
        ))

    def test_invalid_payload_type(self):
        self.assertFalse(safe_credential_payload(
            "not bytes", self.NEW
        ))

    def test_invalid_body(self):
        self.assertFalse(safe_credential_payload(
            b"[]", self.NEW
        ))

    def test_empty_credential(self):
        self.assertFalse(safe_credential_payload(
            self.wire({"input": "task"}), ""
        ))

    def test_invalid_credential(self):
        self.assertTrue(
            contains_credential("task", 123)
        )

    def test_missing_previous_credential(self):
        self.assertTrue(safe_credential_payload(
            self.wire({"input": "task"}),
            self.NEW, None,
        ))

    def test_excessive_nesting(self):
        value = "task"

        for _ in range(70):
            value = [value]

        self.assertTrue(
            contains_credential(value, self.NEW)
        )

    def test_no_false_match(self):
        self.assertFalse(contains_credential(
            {"input": "ordinary text"},
            self.NEW,
        ))
