"""Trusted recovery composition; disabled without explicit authorization."""

from .config import read_secret
from .recovery_config import RecoveryConfig
from .recovery_coordinator import (
    RecoveryCoordinator,
    RecoveryPolicy,
)
from .recovery_transport import RecoveryTransport


def runtime_policy(controller, config):
    if not isinstance(config, RecoveryConfig):
        return RecoveryPolicy()

    if not config.paid_probe_enabled():
        return RecoveryPolicy()

    cfg = controller.cfg
    store = controller.store

    if cfg.mode not in ("nghimmo", "orimise"):
        return RecoveryPolicy()

    with store.tx() as c:
        paused = store.value(c, "paused", "0") != "0"

        from .recovery_safety import recovery_locks

        locks = recovery_locks(store, c)
        emergency = locks["emergency_stop"]
        security = locks["security_blocked"]
        approval = locks["approval_pending"]

    return RecoveryPolicy(
        enabled=config.enabled,
        paid_probe_authorized=config.paid_probe_authorized,
        daily_limit=cfg.max_requests_per_day,
        task_limit=getattr(
            cfg, "max_requests_per_task", 0
        ),
        probe_limit=config.max_paid_probes_per_day,
        emergency_stop=(
            paused or emergency or controller.stopping
        ),
        security_blocked=security,
        approval_pending=approval,
    )


def build_recovery(controller, config):
    if not isinstance(config, RecoveryConfig):
        raise ValueError("invalid_recovery_config")

    if not config.paid_probe_enabled():
        return None

    cfg = controller.cfg

    if cfg.mode not in ("nghimmo", "orimise"):
        return None

    if not cfg.key_file:
        return None

    transport = RecoveryTransport(
        cfg.base_url,
        cfg.model,
        lambda: read_secret(cfg.key_file),
    )

    return RecoveryCoordinator(
        controller.store,
        cfg.model,
        transport,
        lambda: runtime_policy(controller, config),
        enforce_persisted_safety=True,
    )
