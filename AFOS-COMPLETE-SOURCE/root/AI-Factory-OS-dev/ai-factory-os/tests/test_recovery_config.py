import unittest

from ai_factory.recovery_config import RecoveryConfig


class RecoveryConfigTests(unittest.TestCase):
    def test_disabled_default(self):
        config = RecoveryConfig()
        self.assertFalse(config.enabled)
        self.assertFalse(config.paid_probe_enabled())

    def test_empty_mapping(self):
        self.assertEqual(
            RecoveryConfig.from_mapping({}),
            RecoveryConfig(),
        )

    def test_enabled_without_paid_budget(self):
        config = RecoveryConfig(enabled=True)
        self.assertFalse(config.paid_probe_enabled())

    def test_explicit_authorization(self):
        config = RecoveryConfig(
            enabled=True,
            paid_probe_authorized=True,
            max_paid_probes_per_day=2,
        )
        self.assertTrue(config.paid_probe_enabled())

    def test_unknown_setting(self):
        with self.assertRaises(ValueError):
            RecoveryConfig.from_mapping({
                "unlimited": True
            })

    def test_invalid_mapping(self):
        with self.assertRaises(ValueError):
            RecoveryConfig.from_mapping([])

    def test_invalid_enabled(self):
        with self.assertRaises(ValueError):
            RecoveryConfig(enabled="true")

    def test_invalid_authorization(self):
        with self.assertRaises(ValueError):
            RecoveryConfig(
                enabled=True,
                paid_probe_authorized=1,
            )

    def test_negative_budget(self):
        with self.assertRaises(ValueError):
            RecoveryConfig(
                max_paid_probes_per_day=-1
            )

    def test_excessive_budget(self):
        with self.assertRaises(ValueError):
            RecoveryConfig(
                enabled=True,
                paid_probe_authorized=True,
                max_paid_probes_per_day=4,
            )

    def test_boolean_budget(self):
        with self.assertRaises(ValueError):
            RecoveryConfig(
                max_paid_probes_per_day=True
            )

    def test_float_budget(self):
        with self.assertRaises(ValueError):
            RecoveryConfig(
                max_paid_probes_per_day=1.0
            )

    def test_disabled_authorization(self):
        with self.assertRaises(ValueError):
            RecoveryConfig(
                paid_probe_authorized=True,
                max_paid_probes_per_day=1,
            )

    def test_missing_budget(self):
        with self.assertRaises(ValueError):
            RecoveryConfig(
                enabled=True,
                paid_probe_authorized=True,
            )

    def test_unauthorized_budget(self):
        with self.assertRaises(ValueError):
            RecoveryConfig(
                enabled=True,
                max_paid_probes_per_day=1,
            )

    def test_immutable_config(self):
        config = RecoveryConfig()

        with self.assertRaises(AttributeError):
            config.paid_probe_authorized = True

    def test_maximum_valid_budget(self):
        config = RecoveryConfig(
            enabled=True,
            paid_probe_authorized=True,
            max_paid_probes_per_day=3,
        )
        self.assertTrue(config.paid_probe_enabled())
