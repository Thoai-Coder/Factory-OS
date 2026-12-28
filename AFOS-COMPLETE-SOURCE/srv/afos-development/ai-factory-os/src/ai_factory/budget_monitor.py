"""Persistent budget warnings without any model requests."""

from .recovery_budget import usage_snapshot


class BudgetMonitor:
    def __init__(self, store, daily_limit):
        if type(daily_limit) is not int or daily_limit < 1:
            raise ValueError("invalid_daily_limit")

        self.store = store
        self.daily_limit = daily_limit

    def snapshot(self):
        with self.store.tx() as c:
            return usage_snapshot(
                c,
                self.store.clock(),
                self.daily_limit,
            )

    def tick(self):
        with self.store.tx() as c:
            data = usage_snapshot(
                c,
                self.store.clock(),
                self.daily_limit,
            )

            day = str(int(data["day_start"]))
            key = "monitor:budget:" + day

            previous = int(
                self.store.value(c, key, "0")
            )

            threshold = data["threshold"] or 0

            if threshold <= previous:
                return None

            self.store.put(c, key, threshold)

            message = (
                f"Canh bao ngan sach API: {threshold}%.\n"
                f"Yeu cau: {data['requests']}/"
                f"{data['request_limit']}.\n"
                f"Con lai: {data['remaining']}.\n"
                f"Token vao da ghi nhan: "
                f"{data['known_input_tokens']}.\n"
                f"Token ra da ghi nhan: "
                f"{data['known_output_tokens']}.\n"
                f"Yeu cau chua ro token: "
                f"{data['unknown_usage_requests']}.\n"
                "Day la ngan sach noi bo, "
                "khong phai so du nha cung cap."
            )

            if threshold == 100:
                message += (
                    "\nDa cham gioi han trong ngay. "
                    "Khong tu dong tang ngan sach."
                )

            self.store.event(
                c, None,
                "api_budget_warning",
                message,
                True,
            )

            return threshold
