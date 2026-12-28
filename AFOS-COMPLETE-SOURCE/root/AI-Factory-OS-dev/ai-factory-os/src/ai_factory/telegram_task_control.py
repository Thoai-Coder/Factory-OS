"""Conservative owner task control."""

import re


TASK_ID = re.compile(r"[1-9][0-9]{0,17}")

API_REASONS = {
    "auth", "quota", "balance",
    "rate_limit", "upstream",
    "network_or_response",
    "gateway_transport",
    "upstream_timeout",
    "model_unavailable",
}

RETRY_REASONS = {
    "verification_failed",
    "worker_interrupted",
    "interrupted",
}

SECURITY_REASONS = {
    "security",
    "security_violation",
    "secret_export_denied",
    "source_export_denied",
    "protected_scope",
}


def resolve_message(row):
    reason = row["reason"]
    task = row["id"]

    if reason in API_REASONS:
        return (
            f"Nhiệm vụ #{task}: Sự cố API.\n"
            "Kiểm tra tài khoản nhà cung cấp, "
            "quota hoặc thông tin xác thực.\n"
            "Sau khi xử lý, dùng /api_check.\n"
            "Không gửi API key qua Telegram."
        )

    if reason in SECURITY_REASONS:
        return (
            f"Nhiệm vụ #{task}: Bị chặn bảo mật.\n"
            "Cần kiểm tra an toàn riêng. "
            "Không tự động mở khóa."
        )

    if row["status"] == "waiting_approval":
        return (
            f"Nhiệm vụ #{task}: Đang chờ phê duyệt.\n"
            "Không thể bỏ qua bước phê duyệt."
        )

    if row["attempts"] >= row["allowance"]:
        return (
            f"Nhiệm vụ #{task}: Đã hết lượt thử.\n"
            "Cần chủ sở hữu đánh giá và cấp quyền "
            "riêng nếu muốn tiếp tục."
        )

    if reason in RETRY_REASONS:
        return (
            f"Nhiệm vụ #{task}: Cần kiểm tra lỗi.\n"
            f"Có thể yêu cầu /retry {task} "
            "nếu đủ điều kiện."
        )

    return (
        f"Nhiệm vụ #{task}: Cần đánh giá trạng thái.\n"
        f"Dùng /task {task} và /errors."
    )


def retry_task(store, conn, row, cfg):
    task = row["id"]
    now = store.clock()

    if store.value(conn, "paused", "0") != "0":
        return "Hệ thống đang tạm dừng."

    for key in (
        "recovery:emergency_stop",
        "recovery:security_blocked",
        "recovery:approval_pending",
    ):
        if store.value(conn, key, "1") != "0":
            return "Điều kiện an toàn chưa cho phép chạy lại."

    if store.api_blocked(conn, now):
        return "API đang bị chặn. Hãy dùng /api_check."

    if row["status"] not in ("failed", "blocked"):
        return "Trạng thái nhiệm vụ không cho phép chạy lại."

    if row["reason"] not in RETRY_REASONS:
        return "Nguyên nhân lỗi cần được xử lý riêng."

    if row["desired"] != "":
        return "Nhiệm vụ đang có yêu cầu điều khiển khác."

    if row["attempts"] >= row["allowance"]:
        return "Đã hết lượt thử. Không tự tăng giới hạn."

    if row["parent"] is not None:
        return "Nhiệm vụ thuộc đồ thị cần xử lý riêng."

    if conn.execute(
        "SELECT 1 FROM tasks WHERE parent=? LIMIT 1",
        (task,),
    ).fetchone():
        return "Nhiệm vụ có nhiệm vụ con."

    if not conn.execute(
        "SELECT 1 FROM projects "
        "WHERE id=? AND active=1",
        (row["project_id"],),
    ).fetchone():
        return "Dự án không hoạt động."

    if conn.execute(
        "SELECT 1 FROM tasks "
        "WHERE status='waiting_approval' LIMIT 1"
    ).fetchone():
        return "Hệ thống đang chờ phê duyệt."

    task_limit = getattr(
        cfg, "max_requests_per_task", None
    )

    daily_limit = getattr(
        cfg, "max_requests_per_day", None
    )

    if (
        type(task_limit) is not int
        or type(daily_limit) is not int
        or min(task_limit, daily_limit) < 1
    ):
        return "Chưa xác minh được ngân sách API."

    task_used = conn.execute(
        "SELECT COUNT(*) FROM api_requests "
        "WHERE task_id=?",
        (task,),
    ).fetchone()[0]

    daily_used = conn.execute(
        "SELECT COUNT(*) FROM api_requests "
        "WHERE started>=?",
        (now-now%86400,),
    ).fetchone()[0]

    if task_used >= task_limit:
        return "Nhiệm vụ đã hết ngân sách API."

    if daily_used >= daily_limit:
        return "Đã hết ngân sách API trong ngày."

    changed = conn.execute(
        "UPDATE tasks SET status='queued', "
        "available=?, reason='owner_retry' "
        "WHERE id=? AND status=? AND desired='' "
        "AND attempts<allowance",
        (now, task, row["status"]),
    ).rowcount

    if changed != 1:
        return "Trạng thái nhiệm vụ đã thay đổi."

    store.event(
        conn, task, "owner_retry",
        "Owner requested bounded retry", False,
    )

    return (
        f"Đã đưa nhiệm vụ #{task} vào hàng đợi.\n"
        "Giữ nguyên lịch sử, checkpoint và giới hạn."
    )


def handle_task_control(store, conn, cfg, text):
    words = text.split()

    if not words or words[0] not in (
        "/retry", "/resolve",
    ):
        return False

    command = words[0]
    task = None

    if (
        len(words) != 2
        or not TASK_ID.fullmatch(words[1])
    ):
        message = f"Cách dùng: {command} ID"

    else:
        task = int(words[1])

        row = conn.execute(
            "SELECT * FROM tasks WHERE id=?",
            (task,),
        ).fetchone()

        if row is None:
            task = None
            message = "Không tìm thấy nhiệm vụ."

        elif command == "/resolve":
            message = resolve_message(row)

        else:
            message = retry_task(
                store, conn, row, cfg
            )

    store.event(
        conn, task, "telegram_reply",
        message, True,
    )

    return True
