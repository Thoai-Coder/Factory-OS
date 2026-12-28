"""Owner budget reporting without network access."""

from .recovery_budget import usage_snapshot


def budget_report(store, conn, cfg):
    limit = getattr(cfg, "max_requests_per_day", None)

    if type(limit) is not int or limit < 1:
        return None

    data = usage_snapshot(
        conn, store.clock(), limit
    )

    return (
        "💳 NGÂN SÁCH API TRONG NGÀY\n"
        f"Yêu cầu: {data['requests']}/{limit}\n"
        f"Còn lại: {data['remaining']}\n"
        f"Token đầu vào: {data['known_input_tokens']}\n"
        f"Token đầu ra: {data['known_output_tokens']}\n"
        f"Yêu cầu chưa rõ token: "
        f"{data['unknown_usage_requests']}\n"
        f"Lượt kiểm tra phục hồi: {data['probes']}\n"
        f"Ngưỡng cảnh báo: {data['threshold'] or 0}%\n"
        "Chu kỳ ngân sách: ngày UTC.\n"
        "Đây là giới hạn nội bộ, không phải "
        "số dư thực tế của nhà cung cấp."
    )
