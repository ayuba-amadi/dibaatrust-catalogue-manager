"""Fail-closed hosted administrator configuration and OIDC authorization."""
from __future__ import annotations
from collections.abc import Mapping
from dataclasses import dataclass, field
from urllib.parse import urlparse

from catalogue_manager.config import AppConfig


class HostedSecurityError(ValueError):
    """Sanitized hosted configuration error."""


@dataclass(frozen=True, repr=False)
class HostedSecurity:
    _github_token: str = field(repr=False)
    admin_emails: frozenset[str]

    def __repr__(self) -> str:
        return "HostedSecurity(configured=True)"

    @property
    def github_token(self) -> str:
        """For server-side API calls only. Never render or log this property."""
        return self._github_token


def _configured(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip()) and not value.upper().startswith(("REPLACE_", "YOUR_", "PLACEHOLDER"))


def load_hosted_security(secrets: Mapping[str, object]) -> HostedSecurity:
    auth = secrets.get("auth")
    if not isinstance(auth, Mapping):
        raise HostedSecurityError("Hosted identity provider configuration is missing.")
    for key in ("client_id", "client_secret", "cookie_secret", "server_metadata_url", "redirect_uri"):
        if not _configured(auth.get(key)):
            raise HostedSecurityError("Hosted identity provider configuration is incomplete.")
    redirect = urlparse(str(auth["redirect_uri"]))
    metadata = urlparse(str(auth["server_metadata_url"]))
    if redirect.scheme != "https" or not redirect.netloc or redirect.path != "/oauth2callback":
        raise HostedSecurityError("Hosted identity provider redirect configuration is invalid.")
    if metadata.scheme != "https" or not metadata.netloc:
        raise HostedSecurityError("Hosted identity provider metadata configuration is invalid.")
    token = secrets.get("GITHUB_READ_TOKEN")
    if not _configured(token):
        raise HostedSecurityError("Read-only repository credential is missing.")
    supplied = secrets.get("ADMIN_EMAILS")
    if not isinstance(supplied, (list, tuple)) or not supplied or not all(isinstance(x, str) and "@" in x for x in supplied):
        raise HostedSecurityError("Administrator allowlist is missing or invalid.")
    return HostedSecurity(str(token), frozenset(x.casefold().strip() for x in supplied))


def hosted_access_allowed(config: AppConfig, security: HostedSecurity | None, user: Mapping[str, object] | None) -> bool:
    if config.environment != "hosted" or not config.hosted_access_enabled or security is None or user is None:
        return False
    email = user.get("email")
    return bool(user.get("is_logged_in") is True and user.get("email_verified") is True
                and isinstance(email, str) and email.casefold().strip() in security.admin_emails)
