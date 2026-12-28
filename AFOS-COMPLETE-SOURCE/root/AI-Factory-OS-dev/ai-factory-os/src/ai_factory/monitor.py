"""Durable monitoring without AI requests."""

from datetime import datetime, timedelta, timezone
from .telegram_commands import state_name

VN = timezone(timedelta(hours=7))
PROGRESS_INTERVAL = 300
HEARTBEAT_TIMEOUT = 120

API_LABELS = {
    "auth": "Lỗi xác thực API",
    "quota": "Hết hạn mức API",
    "rate_limit": "Giới hạn tốc độ",
    "upstream": "Lỗi nhà cung cấp",
    "daily_request_limit": "Đạt giới hạn yêu cầu",
}


class Monitor:
    def __init__(self, store):
        self.store = store

    def emit(self, conn, kind, message, task=None):
        self.store.event(
            conn, task, kind, message, True
        )

    def transition(self, conn, key, value):
        key = "monitor:" + key
        previous = self.store.value(conn, key)
        if previous == value:
            return False
        self.store.put(conn, key, value)
        return True

    def progress(self, conn, now):
        rows = conn.execute(
            "SELECT id,attempts,allowance,rotations "
            "FROM tasks WHERE status='running'"
        ).fetchall()

        for row in rows:
            key = "monitor:progress:" + str(row["id"])
            previous = float(
                self.store.value(conn, key, "0")
            )

            if now - previous < PROGRESS_INTERVAL:
                continue

            self.emit(
                conn,
                "monitor_progress",
                "Đang thực hiện nhiệm vụ "
                f"#{row['id']}\n"
                f"Lần thử: {row['attempts']}/"
                f"{row['allowance']}\n"
                f"Phiên đã kết thúc: {row['rotations']}",
                row["id"],
            )

            self.store.put(conn, key, now)

    def controller(self, conn, now):
        row = conn.execute(
            "SELECT status,last_heartbeat "
            "FROM controller_runs "
            "ORDER BY started DESC LIMIT 1"
        ).fetchone()

        if row is None:
            state = "unknown"
        elif row["status"] != "running":
            state = "stopped"
        elif now - row["last_heartbeat"] > HEARTBEAT_TIMEOUT:
            state = "stale"
        else:
            state = "healthy"

        previous = self.store.value(
            conn, "monitor:controller"
        )

        if not self.transition(
            conn, "controller", state
        ):
            return

        if state == "stale":
            message = "Cảnh báo: Controller mất heartbeat."
        elif state == "stopped":
            message = "Controller không ở trạng thái chạy."
        elif state == "healthy" and previous in (
            "stale", "stopped"
        ):
            message = "Controller đã hoạt động trở lại."
        else:
            return

        self.emit(
            conn, "monitor_controller", message
        )

    def api(self, conn, now):
        blocked = self.store.api_blocked(conn, now)
        reason = self.store.value(conn, "api_reason")

        if blocked:
            state = reason if reason in API_LABELS else "blocked"
        else:
            state = "open"

        previous = self.store.value(
            conn, "monitor:api"
        )

        if not self.transition(conn, "api", state):
            return

        if blocked:
            message = (
                "Cảnh báo: Cổng API đang bị khóa.\n"
                + API_LABELS.get(
                    reason, "Đang chờ hoặc cần kiểm tra"
                )
            )
        elif previous and previous != "open":
            message = (
                "Cổng API không còn bị khóa. "
                "Chưa xác minh kết nối trực tiếp."
            )
        else:
            return

        self.emit(conn, "monitor_api", message)

    def summary(self, conn, now):
        local = datetime.fromtimestamp(now, VN)

        if local.hour not in (8, 20):
            return

        slot = local.strftime("%Y-%m-%d-%H")

        if not self.transition(
            conn, "summary_slot", slot
        ):
            return

        rows = conn.execute(
            "SELECT status,count(*) AS n "
            "FROM tasks GROUP BY status"
        ).fetchall()

        total = conn.execute(
            "SELECT count(*) FROM api_requests"
        ).fetchone()[0]

        lines = [
            "BÁO CÁO TỔNG HỢP",
            local.strftime("%d/%m/%Y %H:%M"),
        ]

        lines.extend(
            f"{state_name(r['status'])}: {r['n']}"
            for r in rows
        )

        lines.append(
            f"Tổng yêu cầu API đã ghi nhận: {total}"
        )

        lines.append(
            "Điều phối: "
            + (
                "Tạm dừng"
                if self.store.value(conn, "paused") == "1"
                else "Được phép chạy"
            )
        )

        self.emit(
            conn, "monitor_summary", "\n".join(lines)
        )

    def tick(self):
        now = self.store.clock()

        with self.store.tx() as conn:
            self.controller(conn, now)
            self.api(conn, now)
            self.progress(conn, now)
            self.summary(conn, now)
