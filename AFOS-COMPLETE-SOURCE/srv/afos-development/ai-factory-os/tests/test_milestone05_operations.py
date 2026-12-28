import tempfile
import unittest
from pathlib import Path

from ai_factory.failure_injection import (
    FailureInjector,
    InjectedFailure,
    SCENARIOS,
)
from ai_factory.operations import (
    DisabledOffsiteAdapter,
    FilesystemOffsiteAdapter,
    backup,
    prune_backups,
    verify,
)
from ai_factory.cli import cli_parser
from ai_factory.store import Store
from ai_factory.workspace import Workspace


class Milestone05OperationsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store = Store(self.root / "state")
        self.workspace = Workspace(self.store.root)
        project = self.store.project("demo", "goal")
        (self.workspace.path(project) / "README.md").write_text("offline")

    def make_backup(self, name):
        return backup(self.store, self.workspace, self.root / "backups" / name)

    def test_disabled_offsite_never_writes(self):
        with self.assertRaisesRegex(ValueError, "offsite_disabled"):
            DisabledOffsiteAdapter().publish(self.root)

    def test_filesystem_offsite_requires_explicit_enable_and_verifies(self):
        snapshot = self.make_backup("one")
        target_root = self.root / "offsite"
        with self.assertRaisesRegex(ValueError, "offsite_disabled"):
            FilesystemOffsiteAdapter(target_root).publish(snapshot)
        copied = FilesystemOffsiteAdapter(target_root, enabled=True).publish(snapshot)
        self.assertEqual(copied.parent, target_root)
        self.assertTrue(verify(copied))

    def test_filesystem_offsite_rejects_nested_destination(self):
        snapshot = self.make_backup("one")
        adapter = FilesystemOffsiteAdapter(snapshot / "nested", enabled=True)
        with self.assertRaisesRegex(ValueError, "invalid_offsite_location"):
            adapter.publish(snapshot)

    def test_retention_keeps_newest_verified_snapshots(self):
        first = self.make_backup("one")
        second = self.make_backup("two")
        third = self.make_backup("three")
        # Make ordering independent of filesystem timestamp resolution.
        first.touch()
        second.touch()
        third.touch()
        removed = prune_backups(first.parent, retain=2)
        self.assertEqual(len(removed), 1)
        self.assertFalse(removed[0].exists())
        self.assertEqual(len([p for p in first.parent.iterdir() if p.is_dir()]), 2)

    def test_corrupt_backup_is_not_pruned(self):
        snapshot = self.make_backup("one")
        self.make_backup("two")
        (snapshot / "manifest.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "invalid_backup_manifest"):
            prune_backups(snapshot.parent, retain=1)

    def test_corrupt_retained_backup_blocks_all_deletion(self):
        newest = self.make_backup("newest")
        oldest = self.make_backup("oldest")
        newest.touch()
        oldest.touch()
        (newest / "manifest.json").write_text("{}")

        with self.assertRaisesRegex(ValueError, "invalid_backup_manifest"):
            prune_backups(newest.parent, retain=1)

        self.assertTrue(newest.exists())
        self.assertTrue(oldest.exists())

    def test_retention_rejects_root_symlink(self):
        snapshots = self.root / "backups"
        snapshots.mkdir()
        link = self.root / "backup-link"
        link.symlink_to(snapshots, target_is_directory=True)

        with self.assertRaisesRegex(ValueError, "invalid_backup_directory"):
            prune_backups(link, retain=1)

    def test_retention_rejects_visible_incomplete_snapshot(self):
        snapshots = self.root / "backups"
        snapshots.mkdir()
        (snapshots / "incomplete").mkdir()

        with self.assertRaisesRegex(ValueError, "invalid_backup_manifest"):
            prune_backups(snapshots, retain=1)

    def test_failure_injector_is_explicit_and_one_shot(self):
        injector = FailureInjector("backup_corruption")
        self.assertEqual(injector.armed("backup_corruption"), 1)
        with self.assertRaises(InjectedFailure) as caught:
            injector.trigger("backup_corruption")
        self.assertEqual(caught.exception.scenario, "backup_corruption")
        self.assertFalse(injector.trigger("backup_corruption"))

    def test_failure_scenario_catalog_is_bounded(self):
        self.assertIn("process_sigkill", SCENARIOS)
        self.assertIn("restore_failure", SCENARIOS)
        with self.assertRaisesRegex(ValueError, "unknown_failure_scenario"):
            FailureInjector("network")

    def test_cli_exposes_opt_in_retention(self):
        args = cli_parser().parse_args([
            "backup", str(self.root / "backups" / "manual"), "--retain", "2"
        ])
        self.assertEqual(args.retain, 2)


if __name__ == "__main__":
    unittest.main()
