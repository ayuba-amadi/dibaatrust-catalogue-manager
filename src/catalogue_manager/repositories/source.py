"""Read-only local Git and GitHub CLI repository metadata access."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any
from catalogue_manager.models import repository_path


class SourceError(RuntimeError):
    """Sanitized source access error."""


def _run(args: list[str], timeout: int) -> str:
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=False)
    except FileNotFoundError:
        raise SourceError("Required Git or GitHub CLI executable is unavailable.") from None
    except subprocess.TimeoutExpired:
        raise SourceError("Repository request timed out.") from None
    if result.returncode:
        output = result.stderr.lower()
        if "rate limit" in output:
            message = "GitHub API rate limit reached."
        elif "authentication" in output or "authenticate" in output or "login" in output:
            message = "GitHub authentication is unavailable."
        elif "not found" in output or "forbidden" in output or "permission" in output:
            message = "Repository access denied or repository unavailable."
        else:
            message = "Repository metadata request failed."
        raise SourceError(message)
    return result.stdout


class LocalSource:
    def __init__(self, path: Path, timeout: int = 15):
        if not path.is_dir() or not (path / ".git").exists():
            raise SourceError("Configured local source repository is unavailable or invalid.")
        self.path = path
        self.timeout = timeout

    def git(self, *args: str) -> str:
        return _run(["git", "-C", str(self.path), *args], self.timeout)

    def branch(self) -> str:
        return self.git("branch", "--show-current").strip()

    def commit(self, ref: str = "HEAD") -> str:
        value = self.git("rev-parse", "--verify", f"{ref}^{{commit}}").strip()
        if len(value) != 40 or any(c not in "0123456789abcdef" for c in value):
            raise SourceError("Invalid source commit identifier.")
        return value

    def tree(self, commit: str) -> list[dict[str, Any]]:
        output = self.git("ls-tree", "-r", "-z", commit)
        rows = []
        for entry in output.split("\0"):
            if not entry:
                continue
            try:
                header, path = entry.split("\t", 1)
                mode, kind, oid = header.split()
                repository_path(path)
                if kind == "blob":
                    rows.append({"path": path, "sha": oid, "size": None, "type": kind})
            except (ValueError, TypeError):
                raise SourceError("Invalid local Git tree metadata.") from None
        return rows

    def available(self, path: str) -> bool:
        repository_path(path)
        return (self.path / path).is_file()

    def metadata(self, commit: str, path: str, max_bytes: int = 1_000_000) -> bytes:
        repository_path(path)
        try:
            result = subprocess.run(["git", "-C", str(self.path), "show", f"{commit}:{path}"],
                                    capture_output=True, timeout=self.timeout, check=False)
        except (FileNotFoundError, subprocess.TimeoutExpired):
            raise SourceError("Metadata file retrieval failed.") from None
        if result.returncode or len(result.stdout) > max_bytes:
            raise SourceError("Metadata file unavailable or exceeds size limit.")
        return result.stdout


class GitHubSource:
    def __init__(self, owner: str, name: str, timeout: int = 15):
        if not owner or not name or any(x in owner + name for x in ("/", "..", " ")):
            raise SourceError("Invalid GitHub repository configuration.")
        self.repository = f"{owner}/{name}"
        self.timeout = timeout

    def api(self, endpoint: str) -> dict[str, Any]:
        if not shutil.which("gh"):
            raise SourceError("GitHub CLI is unavailable.")
        try:
            data = json.loads(_run(["gh", "api", endpoint], self.timeout))
        except json.JSONDecodeError:
            raise SourceError("GitHub returned invalid JSON metadata.") from None
        if not isinstance(data, dict):
            raise SourceError("GitHub returned invalid JSON metadata.")
        return data

    def metadata(self) -> dict[str, Any]:
        return self.api(f"repos/{self.repository}")

    def commit(self, branch: str) -> str:
        import urllib.parse
        data = self.api(f"repos/{self.repository}/commits/{urllib.parse.quote(branch, safe='')}")
        oid = data.get("sha")
        if not isinstance(oid, str) or len(oid) != 40:
            raise SourceError("GitHub returned invalid commit metadata.")
        return oid

    def tree(self, commit: str) -> tuple[list[dict[str, Any]], bool]:
        endpoint = f"repos/{self.repository}/git/trees/"
        data = self.api(endpoint + commit + "?recursive=1")
        rows = data.get("tree")
        if not isinstance(rows, list):
            raise SourceError("GitHub returned invalid tree metadata.")
        if not data.get("truncated", False):
            return rows, True
        # Recursive GitHub trees can truncate. Walk every root subtree, then nested truncated trees.
        root = self.api(endpoint + commit)
        children = root.get("tree")
        if not isinstance(children, list) or root.get("truncated"):
            return rows, False
        collected = []
        complete = True
        for child in children:
            if child.get("type") == "blob":
                collected.append(child)
            elif child.get("type") == "tree":
                subtree, ok = self._subtree(endpoint, child["sha"], child["path"])
                collected.extend(subtree)
                complete &= ok
        return collected, complete

    def _subtree(self, endpoint: str, sha: str, prefix: str) -> tuple[list[dict[str, Any]], bool]:
        data = self.api(endpoint + sha + "?recursive=1")
        rows = data.get("tree")
        if not isinstance(rows, list):
            return [], False
        if not data.get("truncated"):
            return [{**row, "path": prefix + "/" + row["path"]} for row in rows], True
        direct = self.api(endpoint + sha)
        children = direct.get("tree")
        if not isinstance(children, list) or direct.get("truncated"):
            return [], False
        collected = []
        complete = True
        for child in children:
            path = prefix + "/" + child["path"]
            if child.get("type") == "blob":
                collected.append({**child, "path": path})
            elif child.get("type") == "tree":
                nested, ok = self._subtree(endpoint, child["sha"], path)
                collected.extend(nested)
                complete &= ok
        return collected, complete

    def read_metadata(self, commit: str, path: str, max_bytes: int = 1_000_000) -> bytes:
        import base64
        import urllib.parse
        repository_path(path)
        data = self.api(f"repos/{self.repository}/contents/{urllib.parse.quote(path, safe='/')}?ref={commit}")
        if data.get("size", max_bytes + 1) > max_bytes or data.get("encoding") != "base64":
            raise SourceError("Metadata file unavailable or exceeds size limit.")
        try:
            content = base64.b64decode(data["content"], validate=False)
        except (KeyError, ValueError):
            raise SourceError("Invalid metadata file encoding.") from None
        if len(content) > max_bytes:
            raise SourceError("Metadata file exceeds size limit.")
        return content


def read_blob(config, oid: str, size: int | None) -> bytes:
    """Fetch one selected Git blob, bounded by configured asset limit."""
    import base64
    import hashlib
    import re
    if config.environment != "local":
        raise SourceError("Hosted asset access is disabled.")
    if not re.fullmatch(r"[0-9a-f]{40}", oid or ""):
        raise SourceError("Invalid Git object identifier.")
    if size is None or size > config.max_asset_download_bytes:
        raise SourceError("Asset size is unavailable or exceeds configured limit.")
    if config.source_repository_path:
        try:
            result = subprocess.run(["git", "-C", str(config.source_repository_path), "cat-file", "blob", oid],
                capture_output=True, timeout=config.request_timeout_seconds, check=False)
            if result.returncode == 0:
                content = result.stdout
            else:
                content = None
        except (FileNotFoundError, subprocess.TimeoutExpired):
            content = None
        if content is not None:
            if len(content) != size or hashlib.sha1(b"blob " + str(len(content)).encode() + b"\0" + content).hexdigest() != oid:
                raise SourceError("Asset failed Git object verification.")
            return content
    endpoint = f"repos/{config.github_repository_owner}/{config.github_repository_name}/git/blobs/{oid}"
    data = GitHubSource(config.github_repository_owner, config.github_repository_name, config.request_timeout_seconds).api(endpoint)
    if data.get("encoding") != "base64" or data.get("size") != size:
        raise SourceError("Asset metadata is invalid or unavailable.")
    try:
        content = base64.b64decode(data["content"], validate=False)
    except (KeyError, ValueError):
        raise SourceError("Asset encoding is invalid.") from None
    if len(content) != size or hashlib.sha1(b"blob " + str(len(content)).encode() + b"\0" + content).hexdigest() != oid:
        raise SourceError("Asset failed Git object verification.")
    return content
