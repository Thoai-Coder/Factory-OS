"""Safe notification rendering from bounded metadata."""

LABELS = {
    "monitor_progress": (
        "Nhiệm vụ đang được thực hiện. "
        "Dùng /progress để xem tiến độ."
    ),
    "monitor_summary": (
        "Đã đến kỳ báo cáo tổng hợp. "
        "Dùng /report để xem chi tiết."
    ),
    "monitor_controller": (
        "Trạng thái Controller đã thay đổi. "
        "Dùng /health để kiểm tra."
    ),
    "monitor_api": (
        "Trạng thái cổng API đã thay đổi. "
        "Dùng /api_check để kiểm tra."
    ),
    "observer_error": (
        "Tiến trình giám sát gặp sự cố."
    ),
    "observer_recovered": (
        "Tiến trình giám sát đã phục hồi."
    ),
    "api_blocked": (
        "API đang bị chặn. "
        "Dùng /api_check và /budget để kiểm tra."
    ),
    "api_backoff": (
        "API tạm thời không khả dụng. "
        "Hệ thống đang chờ."
    ),
    "api_recovered": (
        "API đã vượt qua kiểm tra phục hồi."
    ),
    "api_budget_warning": (
        "Ngân sách API đã chạm ngưỡng cảnh báo. "
        "Dùng /budget để kiểm tra."
    ),
    "task_operational_alert": (
        "Nhiệm vụ cần được kiểm tra. "
        "Dùng /blocked hoặc /task ID."
    ),
    "task_api_resumed": (
        "Nhiệm vụ đủ điều kiện đã được đưa lại vào hàng đợi."
    ),
    "low_memory": "Cảnh báo: RAM khả dụng thấp.",
    "low_disk": "Cảnh báo: dung lượng ổ đĩa thấp.",
    "resource_recovered": "Tài nguyên đã phục hồi.",
    "succeeded": "Nhiệm vụ đã hoàn thành.",
    "failed": "Nhiệm vụ thất bại.",
    "blocked": "Nhiệm vụ bị chặn.",
    "verification_failed": "Kiểm thử không thành công.",
    "repair_exhausted": "Đã hết lượt sửa lỗi.",
    "worker_crash": "Tiến trình xử lý gặp sự cố.",
    "owner_action_required": (
        "Cần chủ sở hữu kiểm tra và xử lý."
    ),
    "security_violation": (
        "Thao tác bị chặn vì chính sách bảo mật."
    ),
    "controller_stale": (
        "Controller không cập nhật trạng thái đúng hạn."
    ),
    "controller_recovered": (
        "Controller đã cập nhật trạng thái trở lại."
    ),
    "task_completed": "Nhiệm vụ đã hoàn thành.",
}


def safe_notification(row, *, store=None):
    event = row.get("event_id")
    task = row.get("task_id")
    kind = row.get("kind")

    if type(event) is not int or event < 1:
        raise ValueError("invalid_event_id")

    header = f"AI-Factory OS | Sự kiện #{event}"

    if type(task) is int and task > 0:
        header += f" | Nhiệm vụ #{task}"

    if not isinstance(kind, str):
        kind = ""

    body = LABELS.get(
        kind,
        "Có cập nhật mới. Dùng /status hoặc /history.",
    )

    if kind.startswith("task_completion_"):
        from .completion_reporting import format_event

        body = format_event(row, store=store) or body

    if kind in LABELS:
        header += " | " + kind

    return header + "\n" + body
