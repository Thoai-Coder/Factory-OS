"""Persistent operational alerts without model access."""

import shutil
from pathlib import Path

from .budget_monitor import BudgetMonitor


TASK_STATES = {
    "failed": "Nhiệm vụ thất bại",
    "blocked": "Nhiệm vụ bị chặn",
    "waiting_approval": "Cần chủ sở hữu phê duyệt",
}

REASONS = {
    "auth": "Lỗi xác thực API",
    "quota": "Hết quota hoặc số dư API",
    "verification_failed": "Kiểm thử thất bại",
    "repair_exhausted": "Đã hết lượt sửa lỗi",
    "stagnant": "Không có tiến triển",
    "development_incomplete": "Phát triển chưa hoàn tất",
    "invalid_handoff": "Bàn giao không hợp lệ",
    "task_request_limit": "Hết ngân sách nhiệm vụ",
    "provider_context": "Vượt giới hạn ngữ cảnh",
    "security_violation": "Bị chặn vì bảo mật",
}


def resource_snapshot(path="/"):
    memory_mb = None
    disk_mb = None

    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                memory_mb = int(line.split()[1]) // 1024
                break
    except (OSError, ValueError, IndexError):
        pass

    try:
        disk_mb = shutil.disk_usage(path).free // (1024**2)
    except OSError:
        pass

    return {
        "memory_mb": memory_mb,
        "disk_mb": disk_mb,
    }


class OperationalAlerts:
    def __init__(
        self, store, daily_limit,
        *, min_memory_mb=512,
        min_disk_mb=1024,
        resources=resource_snapshot,
    ):
        self.store = store
        self.budget = BudgetMonitor(store, daily_limit)
        self.resources = resources
        self.min_memory_mb = min_memory_mb
        self.min_disk_mb = min_disk_mb

    def transition(self, c, key, state, kind, message, task=None):
        key = "ops:" + key

        if self.store.value(c, key) == state:
            return False

        self.store.put(c, key, state)

        if message:
            self.store.event(c, task, kind, message, True)

        return True

    def check_resource(self, c, name, value, limit):
        if type(value) is not int or value < 0:
            return

        state = "low" if value < limit else "normal"
        key = "resource:" + name

        previous = self.store.value(c, "ops:" + key)

        label = "RAM" if name == "memory" else "Ổ đĩa"

        if state == "low":
            message = (
                f"Cảnh báo: {label} còn {value} MB. "
                f"Ngưỡng cảnh báo {limit} MB."
            )
            kind = "low_" + name
        elif previous == "low":
            message = f"{label} đã trở lại mức bình thường."
            kind = "resource_recovered"
        else:
            message = ""
            kind = "resource_normal"

        self.transition(c, key, state, kind, message)

    def check_tasks(self, c):
        rows = c.execute("""
            SELECT id,status,reason,attempts,allowance
            FROM tasks ORDER BY id
        """).fetchall()

        for row in rows:
            task_id = row["id"]
            status = row["status"]
            reason = row["reason"] or ""

            key = f"task:{task_id}"

            if status not in TASK_STATES:
                self.transition(
                    c, key, status,
                    "task_state", "",
                    task_id,
                )
                continue

            known_reason = REASONS.get(
                reason,
                "Cần kiểm tra trạng thái nhiệm vụ",
            )

            state = (
                f"{status}:{known_reason}:"
                f"{row['attempts']}"
            )

            message = (
                f"#{task_id}: {TASK_STATES[status]}.\n"
                f"{known_reason}.\n"
                f"Lượt thực hiện: {row['attempts']}/"
                f"{row['allowance']}."
            )

            if row["attempts"] >= row["allowance"]:
                message += (
                    "\nĐã hết lượt thực hiện. "
                    "Không tự tăng giới hạn."
                )

            self.transition(
                c, key, state,
                "task_operational_alert",
                message, task_id,
            )

    def tick(self):
        self.budget.tick()

        resources = self.resources()

        with self.store.tx() as c:
            self.check_resource(
                c, "memory",
                resources.get("memory_mb"),
                self.min_memory_mb,
            )

            self.check_resource(
                c, "disk",
                resources.get("disk_mb"),
                self.min_disk_mb,
            )

            self.check_tasks(c)
