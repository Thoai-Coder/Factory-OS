"""Persistent owner recovery requests without network access."""

import json
import math

from .api_recovery_policy import RECOVERABLE_REASONS

KEY = "api_recovery:manual_request"
MIN_INTERVAL = 60
MAX_AGE = 900


def load_request(store, conn):
    raw = store.value(conn, KEY, "")

    if not raw or len(raw) > 2048:
        return None

    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return None

    if not isinstance(data, dict):
        return None

    if set(data) != {"generation", "created", "pending"}:
        return None

    if not isinstance(data["generation"], str):
        return None

    if type(data["pending"]) is not bool:
        return None

    created = data["created"]

    if (
        type(created) not in (int, float)
        or not math.isfinite(created)
        or created < 0
    ):
        return None

    return data


def save_request(store, conn, data):
    store.put(
        conn, KEY,
        json.dumps(data, sort_keys=True)
    )


def request_check(store, conn, cfg):
    now = store.clock()

    if store.value(conn, "paused", "0") != "0":
        return "paused"

    if not store.api_blocked(conn, now):
        return "gate_open"

    reason = store.value(conn, "api_reason")

    if reason not in RECOVERABLE_REASONS:
        return "not_recoverable"

    config = getattr(cfg, "recovery", None)

    from .recovery_config import RecoveryConfig

    if (
        not isinstance(config, RecoveryConfig)
        or not config.paid_probe_enabled()
    ):
        return "not_authorized"

    for key in (
        "recovery:emergency_stop",
        "recovery:security_blocked",
        "recovery:approval_pending",
    ):
        if store.value(conn, key, "1") != "0":
            return "safety_blocked"

    if conn.execute(
        "SELECT 1 FROM tasks "
        "WHERE status='waiting_approval' LIMIT 1"
    ).fetchone():
        return "safety_blocked"

    generation = store.value(
        conn, "api_recovery:generation"
    )

    if not generation:
        return "not_recoverable"

    previous = load_request(store, conn)

    if previous and previous["generation"] == generation:
        age = now - previous["created"]

        if age < MIN_INTERVAL:
            return "rate_limited"

        if previous["pending"] and age <= MAX_AGE:
            return "already_pending"

    save_request(store, conn, {
        "generation": generation,
        "created": now,
        "pending": True,
    })

    return "queued"


def take_request(store, *, consume=True):
    if type(consume) is not bool:
        return False
    with store.tx() as conn:
        data = load_request(store, conn)

        if not data or not data["pending"]:
            return False

        now = store.clock()

        valid = (
            0 <= now-data["created"] <= MAX_AGE
            and store.value(conn, "paused", "0") == "0"
            and store.api_blocked(conn, now)
            and data["generation"] == store.value(
                conn, "api_recovery:generation"
            )
        )

        if consume or not valid:
            data["pending"] = False
            save_request(store, conn, data)

        return valid


MESSAGES = {
    "paused":
        "Hệ thống đang tạm dừng.",
    "gate_open":
        "Không có khóa API đang hoạt động. "
        "Chưa thực hiện kiểm tra kết nối.",
    "not_recoverable":
        "Sự cố này cần được xử lý riêng.",
    "not_authorized":
        "Chưa có quyền kiểm tra API trả phí.",
    "safety_blocked":
        "Điều kiện an toàn chưa cho phép kiểm tra.",
    "rate_limited":
        "Vui lòng chờ ít nhất 60 giây.",
    "already_pending":
        "Đã có yêu cầu kiểm tra đang chờ.",
    "queued":
        "Đã tiếp nhận yêu cầu kiểm tra API. "
        "Controller sẽ xử lý khi đủ điều kiện "
        "an toàn và ngân sách.",
}


def acknowledge_request(store, conn, generation):
    data = load_request(store, conn)

    if not data or not data["pending"]:
        return False

    if data["generation"] != generation:
        return False

    data["pending"] = False
    save_request(store, conn, data)
    return True
