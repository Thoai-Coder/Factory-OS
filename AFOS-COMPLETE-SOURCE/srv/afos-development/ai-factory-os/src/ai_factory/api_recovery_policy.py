"""Fail-closed API recovery policy without network access."""

from dataclasses import dataclass
from .recovery_classification import classify_recovery_reason

BUDGET_THRESHOLDS = (50, 75, 90, 100)

OWNER_REASONS = frozenset({
    "auth",
    "quota",
    "balance",
    "budget",
    "daily_request_limit",
    "security",
    "approval",
    "repair_exhausted",
})

TRANSIENT_REASONS = frozenset({
    "rate_limit",
    "upstream",
    "timeout",
    "network",
    "model_unavailable",
    "network_or_response",
    "gateway_transport",
    "upstream_timeout",
})

RECOVERABLE_REASONS = frozenset({
    "auth",
    "quota",
    "balance",
}) | TRANSIENT_REASONS

MESSAGES = {
    "auth": (
        "API không xác thực được.",
        "Cập nhật thông tin xác thực qua kênh bảo mật."
    ),
    "quota": (
        "API đã đạt hạn mức.",
        "Kiểm tra quota hoặc số dư tại nhà cung cấp."
    ),
    "balance": (
        "Nhà cung cấp báo không đủ số dư.",
        "Kiểm tra và bổ sung số dư nếu cần."
    ),
    "budget": (
        "Đã hết ngân sách nội bộ.",
        "Cần chủ sở hữu phê duyệt ngân sách mới."
    ),
    "daily_request_limit": (
        "Đã đạt giới hạn yêu cầu trong ngày.",
        "Chờ chu kỳ ngân sách hoặc phê duyệt hợp lệ."
    ),
    "rate_limit": (
        "API đang giới hạn tốc độ.",
        "Hệ thống sẽ chờ trước khi kiểm tra lại."
    ),
    "upstream": (
        "Nhà cung cấp API gặp sự cố.",
        "Hệ thống sẽ kiểm tra lại có giới hạn."
    ),
    "timeout": (
        "Kết nối API quá thời gian.",
        "Hệ thống sẽ kiểm tra lại có giới hạn."
    ),
    "network": (
        "Kết nối mạng gặp sự cố.",
        "Hệ thống sẽ kiểm tra lại có giới hạn."
    ),
    "model_unavailable": (
        "Model AI không khả dụng.",
        "Kiểm tra tình trạng model."
    ),
    "security": (
        "Hành động bị chặn bởi chính sách bảo mật.",
        "Cần chủ sở hữu xem xét."
    ),
    "approval": (
        "Nhiệm vụ đang chờ phê duyệt.",
        "Cần chủ sở hữu xem xét."
    ),
    "repair_exhausted": (
        "Đã hết số lần sửa lỗi cho phép.",
        "Cần chủ sở hữu xem xét."
    ),
    "context_exhausted": (
        "Không thể tiếp tục với ngữ cảnh hiện tại.",
        "Cần kiểm tra khả năng phục hồi ngữ cảnh."
    ),
}

REASON_ALIASES = {
    "network_or_response": "network",
    "gateway_transport": "network",
    "upstream_timeout": "timeout",
    "provider_context": "context_exhausted",
    "context_rotate": "context_exhausted",
    "task_request_limit": "budget",
    "patch_request_limit": "budget",
    "session_request_limit": "context_exhausted",
    "session_context_limit": "context_exhausted",
    "secret_export_denied": "security",
    "source_export_denied": "security",
}

def alert_message(reason):
    if isinstance(reason, str):
        reason = REASON_ALIASES.get(reason, reason)
    else:
        reason = "unknown"

    title, action = MESSAGES.get(
        reason,
        (
            "Phát hiện sự cố chưa được phân loại.",
            "Cần kiểm tra trạng thái hệ thống."
        ),
    )

    owner = (
        reason in OWNER_REASONS
        or reason not in MESSAGES
    )

    return (
        "CANH BAO" if owner else "THONG BAO",
        title,
        action,
        owner,
    )


def recovery_class(reason):
    """Expose the shared failure class for policy and operational reporting."""
    return classify_recovery_reason(reason)

def budget_threshold(used, limit):
    if (
        type(used) is not int
        or type(limit) is not int
        or used < 0
        or limit <= 0
    ):
        raise ValueError("invalid_budget")

    return max(
        (
            threshold
            for threshold in BUDGET_THRESHOLDS
            if used * 100 >= limit * threshold
        ),
        default=0,
    )

def probe_interval(elapsed):
    if type(elapsed) not in (int, float) or elapsed < 0:
        raise ValueError("invalid_elapsed")

    if elapsed < 900:
        return 300
    if elapsed < 3600:
        return 900
    if elapsed < 86400:
        return 1800
    return 3600

@dataclass(frozen=True)
class RecoveryState:
    reason: str
    operator_paused: bool = True
    emergency_stop: bool = True
    security_blocked: bool = True
    approval_pending: bool = True
    budget_available: bool = False
    credential_valid: bool = False
    model_ready: bool = False
    evidence_fresh: bool = False
    same_block_generation: bool = False
    automatic_recovery_enabled: bool = False

def recovery_decision(state):
    if not isinstance(state, RecoveryState):
        return False, "invalid_state"

    for name in (
        "operator_paused",
        "emergency_stop",
        "security_blocked",
        "approval_pending",
        "budget_available",
        "credential_valid",
        "model_ready",
        "evidence_fresh",
        "same_block_generation",
        "automatic_recovery_enabled",
    ):
        if type(getattr(state, name)) is not bool:
            return False, "invalid_state"

    if not state.automatic_recovery_enabled:
        return False, "disabled"

    if state.operator_paused or state.emergency_stop:
        return False, "operator_stop"

    if state.security_blocked or state.approval_pending:
        return False, "policy_block"

    if state.reason not in RECOVERABLE_REASONS:
        return False, "reason_not_recoverable"

    if not state.budget_available:
        return False, "budget_unavailable"

    if not state.credential_valid:
        return False, "credential_unverified"

    if not state.model_ready:
        return False, "model_unverified"

    if not state.evidence_fresh:
        return False, "stale_evidence"

    if not state.same_block_generation:
        return False, "block_changed"

    return True, "recovery_eligible"

def task_can_resume(
    *,
    status,
    desired,
    attempts,
    allowance,
    api_only_block,
):
    if type(attempts) is not int:
        return False

    if type(allowance) is not int:
        return False

    return (
        status in ("api_wait", "blocked")
        and desired == ""
        and 0 <= attempts < allowance
        and api_only_block is True
    )
