"""Transactional owner-only Telegram task intake."""

import hashlib
import re
import unicodedata


MAX_OBJECTIVE_BYTES = 4096
PROJECT_KEY = "telegram:selected_project"

SENSITIVE = re.compile(
    r"(?i)"
    r"(?:api[_ -]?key|password|passwd|"
    r"secret[_ -]?key|access[_ -]?token|"
    r"bot[_ -]?token|authorization|"
    r"private[_ -]?key|"
    r"sk-[a-z0-9_-]{12,}|"
    r"\d{6,}:[a-z0-9_-]{20,}|"
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----)"
)

PROJECT_ID = re.compile(r"[1-9][0-9]{0,17}")


def reply(store, conn, message, task=None):
    store.event(
        conn, task, "telegram_reply", message, True
    )


def valid_project(conn, project):
    return conn.execute(
        "SELECT 1 FROM projects "
        "WHERE id=? AND active=1",
        (project,),
    ).fetchone() is not None


def valid_objective(text):
    if not isinstance(text, str):
        return False

    try:
        if not 1 <= len(text.encode("utf-8")) <= MAX_OBJECTIVE_BYTES:
            return False
    except UnicodeError:
        return False

    if not text.strip():
        return False

    if any(
        unicodedata.category(ch) in ("Cc", "Cf", "Cs")
        and ch not in "\n\t"
        for ch in text
    ):
        return False

    return SENSITIVE.search(text) is None


def handle_intake(store, conn, cfg, text):
    """Return True when intake consumed the message.

    Caller must authenticate owner and hold the transaction.
    Never call AI, shell commands or external services here.
    """

    if not isinstance(text, str):
        return True

    text = text.strip()

    if not text:
        return True

    words = text.split(maxsplit=2)
    command = words[0]

    if command == "/use":
        if (
            len(words) != 2
            or not PROJECT_ID.fullmatch(words[1])
        ):
            reply(store, conn, "Cách dùng: /use ID")
            return True

        project = int(words[1])

        if not valid_project(conn, project):
            reply(
                store, conn,
                "Dự án không tồn tại hoặc không hoạt động."
            )
            return True

        store.put(conn, PROJECT_KEY, project)

        reply(
            store, conn,
            f"Đã chọn dự án #{project}. "
            "Bạn có thể gửi nội dung nhiệm vụ bằng tiếng Việt."
        )
        return True

    if command == "/new":
        if (
            len(words) != 3
            or not PROJECT_ID.fullmatch(words[1])
        ):
            reply(
                store, conn,
                "Cách dùng: /new ID nội dung nhiệm vụ"
            )
            return True

        project = int(words[1])
        objective = words[2].strip()

    elif text.startswith("/"):
        return False

    else:
        selected = store.value(conn, PROJECT_KEY)

        if not isinstance(selected, str):
            selected = str(selected)

        if not PROJECT_ID.fullmatch(selected):
            reply(
                store, conn,
                "Hãy dùng /projects rồi /use ID để chọn dự án."
            )
            return True

        project = int(selected)
        objective = text

    if not valid_objective(objective):
        reply(
            store, conn,
            "Nội dung không hợp lệ, quá dài hoặc có dấu hiệu "
            "chứa thông tin nhạy cảm. Không gửi mật khẩu "
            "hay thông tin xác thực qua Telegram."
        )
        return True

    if not valid_project(conn, project):
        reply(
            store, conn,
            "Dự án không tồn tại hoặc không hoạt động."
        )
        return True

    if store.value(conn, "paused", "0") == "1":
        reply(
            store, conn,
            "Hệ thống đang tạm dừng. Chưa tạo nhiệm vụ mới."
        )
        return True

    allowance = getattr(cfg, "max_attempts", None)

    if type(allowance) is not int or allowance < 1:
        reply(
            store, conn,
            "Cấu hình nhiệm vụ chưa sẵn sàng."
        )
        return True

    fingerprint = hashlib.sha256(
        ("work\0" + objective).encode("utf-8")
    ).hexdigest()

    existing = conn.execute(
        "SELECT id FROM tasks "
        "WHERE project_id=? AND fingerprint=?",
        (project, fingerprint),
    ).fetchone()

    if existing is not None:
        task = existing["id"]

        reply(
            store, conn,
            f"Nhiệm vụ #{task} đã tồn tại. "
            "Không tạo nhiệm vụ trùng. "
            f"Kiểm tra: /task {task}",
            task,
        )
        return True

    task = store.add_task(
        conn,
        project,
        "Nhiệm vụ Telegram",
        objective,
        "work",
        fingerprint,
        allowance,
    )

    reply(
        store, conn,
        f"Đã tiếp nhận nhiệm vụ #{task}.\n"
        f"Dự án: #{project}\n"
        "Trạng thái: Đang chờ xử lý.\n"
        f"Kiểm tra: /task {task}",
        task,
    )

    return True
