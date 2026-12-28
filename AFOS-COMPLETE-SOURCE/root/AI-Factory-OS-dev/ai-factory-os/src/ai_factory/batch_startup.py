"""Reconcile batch transactions before normal task recovery.

The caller must hold the exclusive controller lock.
Never remove unknown files or contact an AI provider.
"""

import os

from pathlib import Path

from .batch_bridge import BatchBridge
from .batch_catalog import BatchCatalog


def recover_batch_startup(store, manager):
    if os.geteuid() == 0:
        raise ValueError("root_execution_denied")

    directory = (
        Path(store.root)
        / "batch-promotion-journal"
    )

    with store.tx() as conn:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type='table'"
            )
        }

    relevant = bool(
        tables & {
            "batch_catalog",
            "batch_commits",
        }
    )

    if (
        not relevant
        and not directory.exists()
        and not directory.is_symlink()
    ):
        return []

    bridge = BatchBridge(
        store,
        manager,
    )

    catalog = BatchCatalog(bridge)

    results = catalog.recover_all()

    return results
