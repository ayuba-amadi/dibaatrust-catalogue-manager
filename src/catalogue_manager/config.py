"""Typed, sanitized application configuration. No credential values are retained."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from collections.abc import Mapping
import os


class ConfigurationError(ValueError):
    """A safe message suitable for display to an administrator."""


def _positive_int(value: object, name: str) -> int:
    try:
        number = int(str(value))
    except (ValueError, TypeError):
        raise ConfigurationError(f"{name} must be a positive integer.") from None
    if number <= 0:
        raise ConfigurationError(f"{name} must be a positive integer.")
    return number


def _boolean(value: object, name: str) -> bool:
    if isinstance(value, bool):
        return value
    normalized = str(value).lower().strip()
    if normalized in {"true", "1", "yes"}:
        return True
    if normalized in {"false", "0", "no"}:
        return False
    raise ConfigurationError(f"{name} must be a boolean.")


@dataclass(frozen=True, repr=False)
class AppConfig:
    app_name: str = "Dibaa Trust Product Catalogue Manager"
    environment: str = "hosted"
    source_repository_path: Path | None = None
    github_repository_owner: str = "ayuba-amadi"
    github_repository_name: str = "aa-kuraye-shopify"
    source_branch: str = "main"
    request_timeout_seconds: int = 15
    max_asset_download_bytes: int = 50_000_000
    cache_ttl_seconds: int = 300
    hosted_access_enabled: bool = False
    # No hosted authenticator exists in Batch 01. This setting never grants access.

    def __repr__(self) -> str:
        return f"AppConfig(environment={self.environment!r}, hosted_access_enabled={self.hosted_access_enabled!r})"

    def __post_init__(self) -> None:
        if self.environment not in {"local", "hosted"}:
            raise ConfigurationError("APP_ENV must be local or hosted.")
        if not self.app_name.strip():
            raise ConfigurationError("APP_NAME is required.")
        if not self.github_repository_owner.strip() or not self.github_repository_name.strip():
            raise ConfigurationError("GitHub repository owner and name are required.")
        if not self.source_branch.strip():
            raise ConfigurationError("SOURCE_BRANCH is required.")
        for name in ("request_timeout_seconds", "max_asset_download_bytes", "cache_ttl_seconds"):
            if getattr(self, name) <= 0:
                raise ConfigurationError(f"{name} must be positive.")


def load_config(env: Mapping[str, str] | None = None, secrets: Mapping[str, object] | None = None) -> AppConfig:
    """Environment wins over secrets; absent local path remains unavailable."""
    environment = os.environ if env is None else env
    supplied_secrets = {} if secrets is None else secrets

    def get(name: str, default: object) -> object:
        return environment.get(name, supplied_secrets.get(name, default))

    raw_path = get("SOURCE_REPOSITORY_PATH", "")
    path = Path(str(raw_path)).expanduser() if str(raw_path).strip() else None
    return AppConfig(
        app_name=str(get("APP_NAME", "Dibaa Trust Product Catalogue Manager")),
        environment=str(get("APP_ENV", "hosted")).lower().strip(),
        source_repository_path=path,
        github_repository_owner=str(get("GITHUB_REPOSITORY_OWNER", "ayuba-amadi")),
        github_repository_name=str(get("GITHUB_REPOSITORY_NAME", "aa-kuraye-shopify")),
        source_branch=str(get("SOURCE_BRANCH", "main")),
        request_timeout_seconds=_positive_int(get("REQUEST_TIMEOUT_SECONDS", 15), "REQUEST_TIMEOUT_SECONDS"),
        max_asset_download_bytes=_positive_int(get("MAX_ASSET_DOWNLOAD_BYTES", 50_000_000), "MAX_ASSET_DOWNLOAD_BYTES"),
        cache_ttl_seconds=_positive_int(get("CACHE_TTL_SECONDS", 300), "CACHE_TTL_SECONDS"),
        hosted_access_enabled=_boolean(get("HOSTED_ACCESS_ENABLED", False), "HOSTED_ACCESS_ENABLED"),
    )
