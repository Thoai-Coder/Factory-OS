"""Read-only owner commands. No paid calls or raw log export."""

import json

from .operational_alerts import resource_snapshot


ALERT_KINDS = {
    "api_budget_warning": "Cảnh báo ngân sách",
    "api_blocked": "API bị chặn",
    "api_recovered": "API đã phục hồi",
    "task_operational_alert": "Nhiệm vụ cần chú ý",
    "low_memory": "Thiếu RAM",
    "low_disk": "Thiếu dung lượng",
    "resource_recovered": "Tài nguyên đã phục hồi",
}

OUTCOMES = {
    "ready": "Model sẵn sàng",
    "credential_invalid": "Thông tin xác thực không hợp lệ",
    "quota": "Hết quota hoặc số dư",
    "rate_limit": "Đang bị giới hạn tần suất",
    "unavailable": "Nhà cung cấp không khả dụng",
    "model_unverified": "Chưa xác minh được model",
    "budget_denied": "Không được phép sử dụng ngân sách",
    "ambiguous": "Kết quả chưa xác định",
    "interrupted": "Kiểm tra bị gián đoạn",
}


def read_alert_command(store, conn, command, task_id=None):
    if task_id is not None:
        return None

    if command == "/alerts":
        placeholders = ",".join("?" for _ in ALERT_KINDS)

        rows = conn.execute(
            f"""
            SELECT id,task_id,kind
            FROM events
            WHERE kind IN ({placeholders})
            ORDER BY id DESC LIMIT 10
            """,
            tuple(ALERT_KINDS),
        ).fetchall()

        lines = ["Cảnh báo gần đây:"]

        for row in rows:
            line = (
                f"#{row['id']}: "
                f"{ALERT_KINDS[row['kind']]}"
            )

            if row["task_id"] is not None:
                line += f" - nhiệm vụ #{row['task_id']}"

            lines.append(line)

        if not rows:
            lines.append("Chưa có cảnh báo.")

        return ["\n".join(lines)]

    if command == "/notifications":
        row = conn.execute("""
            SELECT
                COUNT(*) AS total,
                SUM(CASE WHEN sent IS NULL AND dead=0
                    THEN 1 ELSE 0 END) AS pending,
                SUM(CASE WHEN sent IS NOT NULL
                    THEN 1 ELSE 0 END) AS delivered,
                SUM(CASE WHEN dead=1
                    THEN 1 ELSE 0 END) AS failed
            FROM outbox
        """).fetchone()

        return [
            "Trạng thái thông báo:\n"
            f"Tổng số: {row['total']}\n"
            f"Đang chờ: {row['pending'] or 0}\n"
            f"Đã gửi: {row['delivered'] or 0}\n"
            f"Gửi thất bại: {row['failed'] or 0}"
        ]

    if command == "/api_check":
        blocked = store.api_blocked(
            conn, store.clock()
        )

        raw = store.value(
            conn, "api_recovery:schedule", ""
        )

        state = {}

        if raw and len(raw) <= 8192:
            try:
                value = json.loads(raw)
                if isinstance(value, dict):
                    state = value
            except ValueError:
                pass

        outcome = state.get("outcome")

        if not isinstance(outcome, str):
            outcome = ""

        return [
            "Trạng thái phục hồi API:\n"
            f"Cổng API: {'Bị chặn' if blocked else 'Mở'}\n"
            f"Kết quả gần nhất: "
            f"{OUTCOMES.get(outcome, 'Chưa xác minh')}\n"
            "Đây là trạng thái đã lưu. "
            "Không thực hiện yêu cầu API mới."
        ]

    if command == "/report":
        counts = conn.execute("""
            SELECT
                COUNT(*) AS total,
                SUM(CASE WHEN status='succeeded'
                    THEN 1 ELSE 0 END) AS succeeded,
                SUM(CASE WHEN status='running'
                    THEN 1 ELSE 0 END) AS running,
                SUM(CASE WHEN status='blocked'
                    THEN 1 ELSE 0 END) AS blocked,
                SUM(CASE WHEN status='failed'
                    THEN 1 ELSE 0 END) AS failed
            FROM tasks
        """).fetchone()

        api = conn.execute("""
            SELECT COUNT(*) FROM api_requests
        """).fetchone()[0]

        resources = resource_snapshot()

        def mb(value):
            return (
                f"{value} MB"
                if type(value) is int
                else "Chưa xác định"
            )

        return [
            "Báo cáo tổng hợp:\n"
            f"Tổng nhiệm vụ: {counts['total']}\n"
            f"Thành công: {counts['succeeded'] or 0}\n"
            f"Đang chạy: {counts['running'] or 0}\n"
            f"Bị chặn: {counts['blocked'] or 0}\n"
            f"Thất bại: {counts['failed'] or 0}\n"
            f"API tích lũy: {api}\n"
            f"RAM khả dụng: {mb(resources['memory_mb'])}\n"
            f"Ổ đĩa trống: {mb(resources['disk_mb'])}"
        ]

    return None
