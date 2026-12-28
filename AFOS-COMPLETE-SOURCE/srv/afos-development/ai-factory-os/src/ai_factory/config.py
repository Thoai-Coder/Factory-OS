from dataclasses import dataclass, field
from .recovery_config import RecoveryConfig
from .adaptive_limits import ContextPolicy, calculate_limits
from pathlib import Path
import tomllib

@dataclass(frozen=True)
class Config:
    mode: str = "mock"
    engine: str = "mock"
    tick_seconds: int = 5
    max_controller_starts: int = 3
    controller_restart_seconds: int = 2
    research_interval_seconds: int = 3600
    web_search_enabled: bool = False
    max_attempts: int = 3
    max_sessions: int = 8
    max_no_progress: int = 2
    max_repairs: int = 2
    max_requests_per_day: int = 120
    max_requests_per_task: int = 30
    max_request_bytes: int = 200000
    max_output_tokens: int = 4096
    model_context_window: int = 1_000_000
    verified_context_window: int = 0
    context_policy: ContextPolicy = field(default_factory=ContextPolicy)
    model_auto_compact_token_limit: int = 20000
    context_rotate_token_limit: int = 16000
    max_requests_per_session: int = 8
    tool_output_token_limit: int = 2048
    max_task_seconds: int = 3600
    session_seconds: int = 240
    max_cpu_seconds: int = 240
    max_memory_mb: int = 2048
    max_processes: int = 64
    max_provider_failures: int = 3
    min_disk_free_mb: int = 512
    auto_backup: bool = False
    backup_interval_seconds: int = 86400
    base_url: str = "https://api.orimise.com/v1"
    model: str = "gpt-6.1-sol"
    reasoning_effort: str = "high"
    key_file: str = ""
    codex_binary: str = "/usr/local/bin/codex"
    telegram_token_file: str = ""
    owner_id: int = 0
    telegram_independent: bool = False
    # Opt-in operation policy. Provider mode remains independent from this.
    autonomous_mode: bool = False
    autonomous_unlimited_retries: bool = False
    autonomous_unlimited_sessions: bool = False
    autonomous_unlimited_controller_restarts: bool = False
    temporary_retry_wait_seconds: int = 120
    independent_verification_required: bool = True

    recovery: RecoveryConfig = field(
        default_factory=RecoveryConfig
    )

    def __post_init__(self):
        if not isinstance(self.recovery, RecoveryConfig):
            raise ValueError("invalid_recovery_config")
        if not isinstance(self.context_policy, ContextPolicy):
            raise ValueError("invalid_context_policy")
        if type(self.telegram_independent) is not bool:
            raise ValueError("invalid_telegram_independent")
        for name in (
            "autonomous_mode", "autonomous_unlimited_retries",
            "autonomous_unlimited_sessions",
            "autonomous_unlimited_controller_restarts",
            "independent_verification_required",
        ):
            if type(getattr(self, name)) is not bool:
                raise ValueError("invalid_" + name)
        if type(self.temporary_retry_wait_seconds) is not int or self.temporary_retry_wait_seconds < 1:
            raise ValueError("invalid_temporary_retry_wait_seconds")
        if self.autonomous_mode and self.temporary_retry_wait_seconds != 120:
            raise ValueError("temporary_retry_wait_must_be_120_seconds")
        if not self.autonomous_mode and any((
            self.autonomous_unlimited_retries,
            self.autonomous_unlimited_sessions,
            self.autonomous_unlimited_controller_restarts,
        )):
            raise ValueError("autonomous_policy_requires_mode")
        if self.telegram_independent and not self.telegram_token_file:
            raise ValueError("telegram_credentials_required")
        if self.mode not in ("mock", "orimise", "xpiki", "nghimmo") or self.engine not in ("mock", "codex"):
            raise ValueError("invalid_adapter")
        if self.reasoning_effort not in ("low", "medium", "high", "xhigh"):
            raise ValueError("invalid_reasoning_effort")
        if self.reasoning_effort == "xhigh" and self.mode != "nghimmo":
            raise ValueError("unsupported_reasoning_effort")
        if (self.mode == "mock") != (self.engine == "mock"):
            raise ValueError("mixed_mock_live")
        for k in ("tick_seconds", "max_controller_starts", "controller_restart_seconds", "research_interval_seconds", "max_attempts",
                  "max_sessions", "max_no_progress", "max_repairs", "max_requests_per_day",
                  "max_requests_per_task", "max_request_bytes", "max_output_tokens",
                  "max_task_seconds", "session_seconds", "max_cpu_seconds", "max_memory_mb", "max_processes",
                  "max_provider_failures", "min_disk_free_mb", "backup_interval_seconds",
                  "model_context_window", "model_auto_compact_token_limit", "context_rotate_token_limit",
                  "max_requests_per_session", "tool_output_token_limit"):
            v = getattr(self, k)
            if type(v) is not int or v < 1:
                raise ValueError("invalid_" + k)
        if type(self.auto_backup) is not bool:
            raise ValueError("invalid_auto_backup")
        if type(self.web_search_enabled) is not bool:
            raise ValueError("invalid_web_search_enabled")
        if self.max_request_bytes > 262144 or self.max_output_tokens > 8192:
            raise ValueError("context_safety_limit")
        if not (self.context_rotate_token_limit < self.model_auto_compact_token_limit
                and self.model_auto_compact_token_limit+self.max_output_tokens+8192 < self.model_context_window
                <= 2000000):
            raise ValueError("invalid_context_budget")
        if self.mode == "orimise" and (self.base_url != "https://api.orimise.com/v1" or not self.key_file
              or not self.model or any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-" for c in self.model)):
            raise ValueError("invalid_live_provider")
        if self.mode == "nghimmo":
            if (self.base_url != "https://api.nghimmo.com/v1" or not self.key_file
                    or self.model not in ("gpt-6.3-astra", "nghi/gpt-6.3-astra")):
                raise ValueError("invalid_live_provider")
        if self.mode == "xpiki":
            if (self.base_url != "https://api.xpiki.com/v1" or not self.key_file
                    or self.model != "gpt-6.3-astra"):
                raise ValueError("invalid_live_provider")
            if (type(self.verified_context_window) is not int
                    or self.verified_context_window < self.model_context_window):
                raise ValueError("xpiki_context_not_verified")
        if bool(self.telegram_token_file) != bool(self.owner_id) or type(self.owner_id) is not int or self.owner_id < 0:
            raise ValueError("invalid_telegram_owner")

    @classmethod
    def load(cls, path=None):
        if not path:
            return cls()
        data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
        controller = dict(data.get("controller", {}))
        provider = dict(data.get("provider", {}))
        execution = dict(data.get("execution", {}))
        telegram = dict(data.get("telegram", {}))
        operations = dict(data.get("operations", {}))
        if "autonomous" in operations and "autonomous_mode" not in operations:
            operations["autonomous_mode"] = operations.pop("autonomous")
        raw_policy = data.get("context_policy", {})
        if not isinstance(raw_policy, dict):
            raise ValueError("invalid_context_policy")
        policy = ContextPolicy(**raw_policy)
        if "token_file" in telegram:
            telegram["telegram_token_file"] = telegram.pop("token_file")
        recovery = RecoveryConfig.from_mapping(
            data.get("recovery", {})
        )
        return cls(
            **controller,
            **provider,
            **execution,
            **telegram,
            **operations,
            context_policy=policy,
            recovery=recovery,
        )

    def adaptive_limits(self, advertised_context_tokens=None):
        """Return validated effective limits; metadata is supplied by adapter."""
        advertised = advertised_context_tokens or self.model_context_window
        return calculate_limits(
            provider=self.mode, model=self.model,
            advertised_context_tokens=advertised,
            verified_context_tokens=self.verified_context_window or None,
            configured_context_tokens=self.model_context_window,
            max_output_tokens=self.max_output_tokens,
            max_payload_bytes=self.max_request_bytes,
            policy=self.context_policy,
        )

def secret_metadata_safe(path, metadata):
    """Validate credential metadata without reading credential contents."""
    import os
    import stat

    if not stat.S_ISREG(metadata.st_mode):
        return False

    if not 0 < metadata.st_size <= 8192:
        return False

    mode = stat.S_IMODE(metadata.st_mode)

    if metadata.st_uid == os.geteuid() and not mode & 0o077:
        return True

    credential_dir = os.environ.get("CREDENTIALS_DIRECTORY")

    if not credential_dir or metadata.st_uid != 0 or mode != 0o440:
        return False

    try:
        return (
            Path(path).resolve(strict=True).parent
            == Path(credential_dir).resolve(strict=True)
        )
    except OSError:
        return False


def read_secret(path):
    import os, stat
    p = Path(path)
    # Reject special files after opening without waiting for a FIFO writer.
    # O_NONBLOCK has no effect on regular credential files.
    fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        s = os.fstat(fd)
        if not secret_metadata_safe(p, s):
            raise ValueError("unsafe_secret_file")
        value = os.read(fd, 8193).decode().strip()
        if not value or "\n" in value:
            raise ValueError("invalid_secret")
        return value
    finally:
        os.close(fd)
