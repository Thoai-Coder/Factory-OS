"""Read-only recovery safety report."""

from .recovery_safety import recovery_locks


def safety_report(store, conn):
    locks = recovery_locks(store, conn)

    paused = (
        store.value(conn, "paused", "0") != "0"
    )

    api_blocked = store.api_blocked(
        conn, store.clock()
    )

    labels = (
        ("emergency_stop", "Dừng khẩn cấp"),
        ("security_blocked", "Khóa bảo mật"),
        ("approval_pending", "Chờ phê duyệt"),
    )

    lines = [
        "AI-Factory OS | An toàn phục hồi"
    ]

    for key, label in labels:
        state = (
            "ĐANG KHÓA"
            if locks[key]
            else "Không khóa"
        )

        lines.append(f"{label}: {state}")

    lines.append(
        "Tạm dừng hệ thống: "
        + ("Có" if paused else "Không")
    )

    lines.append(
        "Cổng API: "
        + ("Đang chặn" if api_blocked else "Không chặn")
    )

    if paused or any(locks.values()):
        lines.append(
            "Tự phục hồi: BỊ CHẶN bởi trạng thái an toàn."
        )
        lines.append(
            "Cần chủ sở hữu rà soát trước khi mở khóa."
        )
    else:
        lines.append(
            "Khóa an toàn không cản trở phục hồi."
        )
        lines.append(
            "Vẫn cần xác minh API, cấu hình và ngân sách."
        )

    lines.append(
        "Lệnh này chỉ xem trạng thái, không mở khóa."
    )

    return "\n".join(lines)
