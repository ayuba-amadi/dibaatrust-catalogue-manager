"""Server-side, read-only GitHub blob retrieval with a scoped credential."""
from __future__ import annotations
import base64
import hashlib
import json
import re
import requests

from catalogue_manager.repositories.source import SourceError


class GitHubTokenSource:
    def __init__(self, owner: str, repository: str, token: str, timeout: int = 15, max_bytes: int = 50_000_000):
        if not re.fullmatch(r"[A-Za-z0-9-]+", owner) or not re.fullmatch(r"[A-Za-z0-9_.-]+", repository):
            raise SourceError("Invalid GitHub repository identity.")
        if not token or not token.strip():
            raise SourceError("Read-only repository credential is missing.")
        self.owner = owner
        self.repository = repository
        self._token = token
        self.timeout = timeout
        self.max_bytes = max_bytes

    def __repr__(self) -> str:
        return f"GitHubTokenSource(repository={self.owner}/{self.repository}, credential=redacted)"

    def read_blob(self, oid: str, expected_size: int | None) -> bytes:
        if not re.fullmatch(r"[0-9a-f]{40}", oid or ""):
            raise SourceError("Invalid Git object identifier.")
        if expected_size is None or expected_size < 0 or expected_size > self.max_bytes:
            raise SourceError("Asset size is unavailable or exceeds configured limit.")
        url = f"https://api.github.com/repos/{self.owner}/{self.repository}/git/blobs/{oid}"
        headers = {"Accept": "application/vnd.github+json", "Authorization": f"Bearer {self._token}",
                   "X-GitHub-Api-Version": "2022-11-28"}
        try:
            with requests.get(url, headers=headers, timeout=self.timeout, stream=True) as response:
                if response.status_code != 200:
                    if response.status_code == 403 and response.headers.get("x-ratelimit-remaining") == "0":
                        raise SourceError("GitHub API rate limit reached.")
                    if response.status_code == 401:
                        raise SourceError("GitHub repository credential was rejected.")
                    if response.status_code == 403:
                        raise SourceError("GitHub repository credential lacks permission for this asset.")
                    if response.status_code == 404:
                        raise SourceError("GitHub asset was not found at the verified source commit.")
                    raise SourceError("Private repository asset is unavailable or access is denied.")
                chunks = []
                received = 0
                limit = int(self.max_bytes * 1.5) + 1_000_000
                for chunk in response.iter_content(chunk_size=65_536):
                    received += len(chunk)
                    if received > limit:
                        raise SourceError("GitHub asset response exceeds size limit.")
                    chunks.append(chunk)
        except requests.RequestException:
            raise SourceError("GitHub asset request failed or timed out.") from None
        try:
            data = json.loads(b"".join(chunks))
            if data.get("encoding") != "base64" or data.get("size") != expected_size or data.get("sha") != oid:
                raise ValueError()
            content = base64.b64decode(data["content"], validate=False)
        except (ValueError, KeyError, TypeError):
            raise SourceError("GitHub returned invalid asset metadata.") from None
        if len(content) != expected_size or hashlib.sha1(b"blob " + str(len(content)).encode() + b"\0" + content).hexdigest() != oid:
            raise SourceError("Asset failed Git object verification.")
        return content
