"""Validated context and request limits, with provider metadata kept untrusted."""
from dataclasses import dataclass
import time


SUPPORTED_CONTEXT_WINDOWS = frozenset((128_000, 200_000, 300_000, 600_000,
                                       1_000_000, 2_000_000))
SAFETY_RESERVE_TOKENS = 8192
OUTPUT_RESERVE_TOKENS = 4096


@dataclass(frozen=True)
class ContextPolicy:
    auto_detect: bool = True
    context_window_percent: int = 90
    auto_compact_percent: int = 70
    context_rotate_percent: int = 60
    max_output_percent: int = 80
    max_payload_percent: int = 90
    refresh_on_provider_change: bool = True
    refresh_on_model_change: bool = True
    refresh_interval_seconds: int = 3600
    fail_closed: bool = True

    def __post_init__(self):
        for name in ("context_window_percent", "auto_compact_percent",
                     "context_rotate_percent", "max_output_percent",
                     "max_payload_percent"):
            value = getattr(self, name)
            if type(value) is not int or not 1 <= value <= 100:
                raise ValueError("invalid_" + name)
        for name in ("auto_detect", "refresh_on_provider_change",
                     "refresh_on_model_change", "fail_closed"):
            if type(getattr(self, name)) is not bool:
                raise ValueError("invalid_" + name)
        if type(self.refresh_interval_seconds) is not int or self.refresh_interval_seconds < 1:
            raise ValueError("invalid_refresh_interval_seconds")
        if not (self.context_rotate_percent < self.auto_compact_percent
                < self.context_window_percent):
            raise ValueError("invalid_context_percent_order")


@dataclass(frozen=True)
class AdaptiveLimits:
    provider: str
    model: str
    advertised_context_tokens: int
    verified_context_tokens: int
    effective_context_tokens: int
    context_threshold_tokens: int
    auto_compact_tokens: int
    rotate_tokens: int
    max_output_tokens: int
    max_payload_bytes: int
    payload_percent: int
    refreshed_at: float

    @property
    def context_limit_tokens(self):
        """Compatibility name used by context accounting and callers."""
        return self.context_threshold_tokens


def _positive_int(value):
    return type(value) is int and value > 0


def advertised_context_from_models(payload, model):
    """Accept only explicit positive context fields in the exact model record."""
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise ValueError("invalid_model_metadata")
    matches = [item for item in payload["data"]
               if isinstance(item, dict) and item.get("id") == model]
    if len(matches) != 1:
        raise ValueError("model_metadata_missing_or_ambiguous")
    item = matches[0]
    values = [item[k] for k in ("context_window", "context_length", "max_context_tokens",
                                "maxInputTokens") if k in item]
    if not values or any(not _positive_int(v) for v in values):
        raise ValueError("invalid_model_context_metadata")
    if len(set(values)) != 1:
        raise ValueError("conflicting_model_context_metadata")
    return values[0]


def advertised_output_from_models(payload, model):
    """Read explicit model output metadata without confusing input and output."""
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise ValueError("invalid_model_metadata")
    matches = [item for item in payload["data"]
               if isinstance(item, dict) and item.get("id") == model]
    if len(matches) != 1:
        raise ValueError("model_metadata_missing_or_ambiguous")
    item = matches[0]
    values = [item[k] for k in ("max_output_tokens", "maxOutputTokens") if k in item]
    if not values:
        return None
    if any(not _positive_int(value) for value in values) or len(set(values)) != 1:
        raise ValueError("invalid_model_output_metadata")
    return values[0]


def calculate_limits(*, provider, model, advertised_context_tokens,
                     verified_context_tokens, configured_context_tokens,
                     max_output_tokens, max_payload_bytes, policy,
                     now=None):
    if not isinstance(policy, ContextPolicy):
        raise ValueError("invalid_context_policy")
    for name, value in (("advertised_context_tokens", advertised_context_tokens),
                        ("configured_context_tokens", configured_context_tokens),
                        ("max_output_tokens", max_output_tokens),
                        ("max_payload_bytes", max_payload_bytes)):
        if not _positive_int(value):
            raise ValueError("invalid_" + name)
    if verified_context_tokens is not None and not _positive_int(verified_context_tokens):
        raise ValueError("invalid_verified_context_tokens")
    # Configured and verified caps are operator boundaries. Advertisement alone
    # can never raise either boundary.
    caps = [advertised_context_tokens, configured_context_tokens]
    if verified_context_tokens is not None:
        caps.append(verified_context_tokens)
    effective = min(caps)
    context_limit = effective * policy.context_window_percent // 100
    compact = effective * policy.auto_compact_percent // 100
    rotate = effective * policy.context_rotate_percent // 100
    output = min(max_output_tokens, effective * policy.max_output_percent // 100)
    if context_limit <= output + SAFETY_RESERVE_TOKENS + OUTPUT_RESERVE_TOKENS:
        raise ValueError("insufficient_context_output_reserve")
    payload = max_payload_bytes * policy.max_payload_percent // 100
    if payload < 1:
        raise ValueError("invalid_payload_limit")
    return AdaptiveLimits(provider, model, advertised_context_tokens,
                          verified_context_tokens or 0, effective, context_limit,
                          compact, rotate, output, payload,
                          policy.max_payload_percent, time.time() if now is None else now)


class MetadataCache:
    """Process-local TTL cache partitioned by provider and model."""
    def __init__(self):
        self._items = {}

    def get(self, provider, model, now, ttl):
        entry = self._items.get((provider, model))
        if entry is None or now - entry[0] > ttl:
            return None
        return entry[1]

    def put(self, provider, model, value, now):
        self._items[(provider, model)] = (now, value)
