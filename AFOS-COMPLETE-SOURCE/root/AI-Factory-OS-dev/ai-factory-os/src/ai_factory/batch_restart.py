"""Recover a known batch transaction after process termination.

Requires a trusted record and scope, plus the exclusive controller lock.
Unknown file versions and missing recovery evidence fail closed.
"""

import os

from .batch_bridge import BatchBridge
from .batch_journal import validate_record
from .workspace import inventory


def recover_known_batch(
    bridge,
    record,
    *,
    scope,
):
    if os.geteuid() == 0:
        raise ValueError("root_execution_denied")

    if not isinstance(bridge, BatchBridge):
        raise ValueError("invalid_batch_bridge")

    validate_record(record)

    row = bridge.commits.binding(
        record,
        scope=scope,
    )

    before, after = bridge.commits.validate_scope(
        record,
        scope,
    )

    project_id = record["project_id"]

    journal = bridge.journal.read(
        project_id
    )

    if journal is not None:
        if journal != record:
            raise ValueError(
                "batch_journal_binding_invalid"
            )

        return bridge.recover(
            record,
            scope=scope,
        )

    current = inventory(
        bridge.manager.path(project_id)
    )

    state = row["state"]

    if state == "prepared":
        # No journal means no source writes were authorized.
        if current != before:
            raise ValueError(
                "batch_journal_missing"
            )

        result = bridge.commits.recover(
            record,
            scope=scope,
        )

        if bridge.commits.binding(
            record,
            scope=scope,
        )["state"] != "rolled_back":
            raise RuntimeError(
                "batch_recovery_incomplete"
            )

        return result

    if state == "committed":
        if current != after:
            raise ValueError(
                "batch_committed_workspace_changed"
            )

        return bridge.commits.recover(
            record,
            scope=scope,
        )

    if state == "rolled_back":
        if current != before:
            raise ValueError(
                "batch_rollback_workspace_changed"
            )

        return bridge.commits.recover(
            record,
            scope=scope,
        )

    raise ValueError(
        "batch_unknown_state"
    )
