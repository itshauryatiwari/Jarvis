"""Configuration for the local Jarvis Core MCP bridge."""

from __future__ import annotations

from dataclasses import dataclass
import ipaddress
import math
import os
from urllib.parse import urlsplit


DEFAULT_CORE_API_BASE_URL = "http://127.0.0.1:8000"
DEFAULT_REQUEST_TIMEOUT_SECONDS = 10.0


class ConfigurationError(ValueError):
    """Raised when an unsafe or malformed local Core endpoint is configured."""


def _validate_loopback_url(value: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ConfigurationError("Core API base URL must be a non-empty URL")

    try:
        parsed = urlsplit(value.strip())
        hostname = parsed.hostname
        port = parsed.port
    except ValueError as exc:
        raise ConfigurationError("Core API base URL is invalid") from exc

    if parsed.scheme not in {"http", "https"} or not hostname:
        raise ConfigurationError("Core API base URL must use HTTP(S) and include a host")
    if parsed.username is not None or parsed.password is not None:
        raise ConfigurationError("Core API base URL must not contain credentials")
    if parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
        raise ConfigurationError("Core API base URL must be an origin without a path or query")

    is_loopback = hostname.casefold() == "localhost"
    if not is_loopback:
        try:
            is_loopback = ipaddress.ip_address(hostname).is_loopback
        except ValueError:
            is_loopback = False
    if not is_loopback:
        raise ConfigurationError("Core API must be configured on a loopback address")

    netloc = f"[{hostname}]" if ":" in hostname else hostname
    if port is not None:
        netloc = f"{netloc}:{port}"
    return f"{parsed.scheme}://{netloc}"


@dataclass(frozen=True, slots=True)
class CoreMCPConfig:
    core_api_base_url: str = DEFAULT_CORE_API_BASE_URL
    request_timeout_seconds: float = DEFAULT_REQUEST_TIMEOUT_SECONDS

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "core_api_base_url", _validate_loopback_url(self.core_api_base_url)
        )
        if (
            not isinstance(self.request_timeout_seconds, (int, float))
            or not math.isfinite(self.request_timeout_seconds)
            or self.request_timeout_seconds <= 0
        ):
            raise ConfigurationError("Core API timeout must be a positive finite number")

    @classmethod
    def from_env(cls) -> CoreMCPConfig:
        base_url = os.environ.get(
            "JARVIS_CORE_API_BASE_URL", DEFAULT_CORE_API_BASE_URL
        )
        raw_timeout = os.environ.get(
            "JARVIS_CORE_API_TIMEOUT_SECONDS",
            str(DEFAULT_REQUEST_TIMEOUT_SECONDS),
        )
        try:
            timeout = float(raw_timeout)
        except (TypeError, ValueError) as exc:
            raise ConfigurationError(
                "JARVIS_CORE_API_TIMEOUT_SECONDS must be a positive number"
            ) from exc
        return cls(core_api_base_url=base_url, request_timeout_seconds=timeout)
