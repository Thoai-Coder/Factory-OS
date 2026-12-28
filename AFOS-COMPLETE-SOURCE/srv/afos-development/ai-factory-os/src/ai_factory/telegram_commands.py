"""Vietnamese Telegram command catalogue and read-only monitoring."""

import os
import shutil
from pathlib import Path

COMMANDS = {
    "start": "Bat dau su dung",
    "help": "Huong dan su dung",
    "status": "Trang thai he thong",
    "server": "Tai nguyen VPS",
    "health": "Suc khoe he thong",
    "projects": "Danh sach du an",
    "tasks": "Danh sach nhiem vu",
    "task": "Chi tiet nhiem vu",
    "progress": "Tien do cong viec",
    "queue": "Hang doi nhiem vu",
    "history": "Lich su hoat dong",
    "api": "Thong ke API",
    "budget": "Ngan sach API",
    "errors": "Thong ke loi",
    "blocked": "Nhiem vu bi chan",
    "pause": "Tam dung nhiem vu",
    "resume": "Tiep tuc nhiem vu",
    "cancel": "Huy nhiem vu",
    "stopall": "Dung khan cap",
    "alerts": "Canh bao",
    "api_check": "Kiem tra API",
    "notifications": "Trang thai thong bao",
    "report": "Bao cao tong hop",
    "use": "Chon du an",
    "new": "Giao nhiem vu",
    "retry": "Chay lai nhiem vu",
    "safety": "Kiem tra khoa an toan",
    "resolve": "Huong dan xu ly loi",
}

DESCRIPTIONS = {
    "start": "Bắt đầu sử dụng",
    "help": "Hướng dẫn sử dụng",
    "status": "Trạng thái hệ thống",
    "server": "Tài nguyên VPS",
    "health": "Sức khỏe hệ thống",
    "projects": "Danh sách dự án",
    "tasks": "Danh sách nhiệm vụ",
    "task": "Chi tiết nhiệm vụ theo ID",
    "progress": "Tiến độ công việc",
    "queue": "Hàng đợi nhiệm vụ",
    "history": "Lịch sử hoạt động",
    "api": "Thống kê API",
    "budget": "Ngân sách API",
    "errors": "Thống kê lỗi",
    "blocked": "Nhiệm vụ bị chặn",
    "pause": "Tạm dừng nhiệm vụ",
    "resume": "Tiếp tục nhiệm vụ",
    "cancel": "Hủy nhiệm vụ",
    "stopall": "Dừng khẩn cấp",
    "alerts": "Danh sách cảnh báo",
    "api_check": "Trạng thái kiểm tra API",
    "notifications": "Trạng thái gửi thông báo",
    "report": "Báo cáo tổng hợp",
    "use": "Chọn dự án theo ID",
    "new": "Giao nhiệm vụ cho dự án",
    "retry": "Chạy lại nhiệm vụ đủ điều kiện",
    "safety": "Kiểm tra khóa an toàn",
    "resolve": "Hướng dẫn xử lý sự cố",
}

STATES = {
    "queued": "Đang chờ",
    "running": "Đang thực hiện",
    "succeeded": "Thành công",
    "failed": "Thất bại",
    "blocked": "Bị chặn",
    "paused": "Tạm dừng",
    "cancelled": "Đã hủy",
    "api_wait": "Chờ API",
    "waiting_repair": "Chờ sửa lỗi",
    "waiting_approval": "Chờ phê duyệt",
}

API_REASONS = {
    "auth": "Lỗi xác thực API",
    "quota": "Hết quota hoặc số dư API",
    "rate_limit": "Giới hạn tốc độ",
    "upstream": "Lỗi nhà cung cấp",
    "timeout": "Quá thời gian kết nối",
    "": "Không có lý do khóa được ghi nhận",
}

def state_name(value):
    return STATES.get(value, "Trạng thái khác")

def menu():
    return [
        {"command": key, "description": DESCRIPTIONS[key]}
        for key in COMMANDS
    ]

def help_pages():
    return [
        (
            "AI-Factory OS | Hướng dẫn 1/3\n"
            "Gửi / hoặc /help - Hướng dẫn sử dụng\n"
            "/start - Mở trung tâm điều khiển\n"
            "/status - Trạng thái hệ thống\n"
            "/server - Tài nguyên máy chủ\n"
            "/health - Kiểm tra trạng thái\n"
            "/safety - Kiểm tra khóa an toàn\n"
            "/projects - Danh sách dự án\n"
            "/use ID - Chọn dự án\n"
            "/new ID nội dung - Giao nhiệm vụ\n"
            "Hoặc gửi nội dung tiếng Việt sau khi chọn dự án."
        ),
        (
            "AI-Factory OS | Hướng dẫn 2/3\n"
            "/tasks - Danh sách nhiệm vụ\n"
            "/task ID - Chi tiết nhiệm vụ\n"
            "/progress - Tiến độ\n"
            "/queue - Hàng đợi\n"
            "/history - Lịch sử\n"
            "/pause ID - Tạm dừng nhiệm vụ\n"
            "/resume ID - Tiếp tục nhiệm vụ\n"
            "/cancel ID - Hủy nhiệm vụ\n"
            "/retry ID - Chạy lại nếu đủ điều kiện\n"
            "/resolve ID - Hướng dẫn xử lý lỗi\n"
            "/stopall - Dừng khẩn cấp"
        ),
        (
            "AI-Factory OS | Hướng dẫn 3/3\n"
            "/api - Trạng thái API\n"
            "/api_check - Yêu cầu kiểm tra API\n"
            "/budget - Ngân sách và token\n"
            "/errors - Lỗi hệ thống\n"
            "/alerts - Cảnh báo\n"
            "/blocked - Nhiệm vụ bị chặn\n"
            "/notifications - Trạng thái thông báo\n"
            "/report - Báo cáo tổng hợp\n"
            "Không gửi API key hoặc mật khẩu qua Telegram."
        ),
    ]

def task_line(row):
    return (
        f"#{row['id']} | {state_name(row['status'])}"
        f" | Lần thử {row['attempts']}/{row['allowance']}"
    )

def server_report():
    values = {}

    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            key, _, value = line.partition(":")
            if key in ("MemTotal", "MemAvailable"):
                values[key] = int(value.split()[0]) * 1024
    except (OSError, ValueError, IndexError):
        pass

    total = values.get("MemTotal", 0)
    available = values.get("MemAvailable", 0)

    disk = shutil.disk_usage("/")
    gib = 1024 ** 3

    try:
        load = os.getloadavg()[0]
        load_text = f"{load:.2f}"
    except OSError:
        load_text = "Không xác định"

    try:
        uptime = int(float(
            Path("/proc/uptime").read_text().split()[0]
        ))
        uptime_text = f"{uptime//86400} ngày {(uptime//3600)%24} giờ"
    except (OSError, ValueError, IndexError):
        uptime_text = "Không xác định"

    ram = (
        f"{available/gib:.2f}/{total/gib:.2f} GiB còn trống"
        if total else "Không xác định"
    )

    return (
        "🖥 TÀI NGUYÊN VPS\n"
        f"CPU logic: {os.cpu_count() or 0}\n"
        f"Tải trung bình 1 phút: {load_text}\n"
        f"RAM khả dụng: {ram}\n"
        f"Ổ đĩa trống: {disk.free/gib:.2f}/{disk.total/gib:.2f} GiB\n"
        f"Thời gian hoạt động: {uptime_text}"
    )

def read_command(store, conn, command, task_id=None):

    from .alert_commands import read_alert_command

    alerts = read_alert_command(
        store, conn, command, task_id
    )

    if alerts is not None:
        return alerts

    if command in ("/", "/help", "/start"):
        return help_pages()

    if command == "/server":
        return [server_report()]

    if command in ("/status", "/health") and task_id is None:
        rows = conn.execute(
            "SELECT status,count(*) AS n FROM tasks GROUP BY status"
        ).fetchall()

        lines = ["📊 TRẠNG THÁI HỆ THỐNG"]

        paused = store.value(conn, "paused") == "1"
        lines.append(
            "Điều phối: " + ("Tạm dừng" if paused else "Được phép chạy")
        )

        blocked = store.api_blocked(conn, store.clock())
        lines.append(
            "Cổng API: " + ("Đang khóa" if blocked else "Không bị khóa")
        )

        lines.extend(
            f"{state_name(r['status'])}: {r['n']}"
            for r in rows
        )

        lines.append("Đây là trạng thái lưu trong hệ thống, không phải phép thử API trực tiếp.")
        return ["\n".join(lines)]

    if command == "/task" or (
        command == "/status" and task_id is not None
    ):
        if task_id is None:
            return ["Cách dùng: /task ID"]

        row = conn.execute(
            "SELECT id,status,attempts,allowance,rotations "
            "FROM tasks WHERE id=?", (task_id,)
        ).fetchone()

        if row is None:
            return ["Không tìm thấy nhiệm vụ."]

        from .completion_reporting import task_report

        lines = [
            "📋 CHI TIẾT NHIỆM VỤ\n"
            + task_line(row)
            + f"\nSố phiên đã xoay vòng: {row['rotations']}"
        ]
        completion_report = task_report(store, task_id, conn=conn)
        if completion_report:
            lines.append("\n" + completion_report)
        return lines

    filters = {
        "/tasks": "1=1",
        "/queue": "status IN ('queued','api_wait')",
        "/progress": "status='running'",
        "/blocked": "status IN ('blocked','waiting_approval','waiting_repair')",
        "/errors": "status IN ('failed','blocked')",
    }

    if command in filters:
        rows = conn.execute(
            "SELECT id,status,attempts,allowance FROM tasks "
            "WHERE " + filters[command] +
            " ORDER BY id DESC LIMIT 6"
        ).fetchall()

        return [
            "\n".join(task_line(r) for r in rows)
            or "Không có nhiệm vụ phù hợp."
        ]

    if command == "/projects":
        rows = conn.execute(
            "SELECT p.id,count(t.id) AS n FROM projects p "
            "LEFT JOIN tasks t ON t.project_id=p.id "
            "GROUP BY p.id ORDER BY p.id DESC LIMIT 10"
        ).fetchall()

        return [
            "\n".join(
                f"Dự án #{r['id']}: {r['n']} nhiệm vụ"
                for r in rows
            ) or "Chưa có dự án."
        ]

    if command in ("/api", "/budget"):
        rows = conn.execute(
            "SELECT status,count(*) AS n "
            "FROM api_requests GROUP BY status"
        ).fetchall()

        total = sum(r["n"] for r in rows)
        ok = sum(r["n"] for r in rows if r["status"] == "ok")

        reason = store.value(conn, "api_reason")

        return [
            "💳 THỐNG KÊ API\n"
            f"Tổng yêu cầu đã ghi nhận: {total}\n"
            f"Thành công: {ok}\n"
            f"Khác hoặc chưa xác định: {total-ok}\n"
            f"{API_REASONS.get(reason, 'Có trạng thái API cần kiểm tra')}\n"
            "Chưa xác minh số dư thực tế của nhà cung cấp."
        ]

    if command in ("/history", "/logs"):
        sql = (
            "SELECT task_id,kind FROM events "
            "WHERE task_id=? ORDER BY id DESC LIMIT 6"
            if task_id is not None else
            "SELECT task_id,kind FROM events ORDER BY id DESC LIMIT 6"
        )

        rows = conn.execute(
            sql, (task_id,) if task_id is not None else ()
        ).fetchall()

        kinds = {
            "queued": "Đưa vào hàng đợi",
            "claimed": "Nhận nhiệm vụ",
            "recovered": "Phục hồi",
            "telegram_reply": "Phản hồi Telegram",
            "succeeded": "Hoàn thành",
            "blocked": "Bị chặn",
            "paused": "Tạm dừng",
            "session_start": "Mở phiên",
            "session_end": "Đóng phiên",
        }

        return [
            "\n".join(
                f"#{r['task_id'] or '-'}: "
                + kinds.get(r["kind"], "Sự kiện hệ thống")
                for r in rows
            ) or "Chưa có lịch sử."
        ]

    return None
