"""Explicit read-only inventory refresh at an immutable commit."""
from pathlib import Path
from catalogue_manager.config import AppConfig
from catalogue_manager.repositories.source import GitHubSource, LocalSource, SourceError
from catalogue_manager.services.inventory import count_catalogue_rows, make_snapshot, save_snapshot, Snapshot

HISTORICAL_MANIFEST = "product-data/catalog/catalog.json"
VOLUME_MANIFEST = "product-production/volume-1/manifests/volume1-products.json"


def refresh(config: AppConfig, state_dir: Path, use_remote: bool = False) -> Snapshot:
    if config.environment != "local":
        raise SourceError("Hosted repository inventory access is disabled.")
    repo_name = f"{config.github_repository_owner}/{config.github_repository_name}"
    source = GitHubSource(config.github_repository_owner, config.github_repository_name, config.request_timeout_seconds) if use_remote else LocalSource(config.source_repository_path, config.request_timeout_seconds) if config.source_repository_path else None
    if source is None:
        raise SourceError("Local source path is not configured.")
    if use_remote:
        metadata = source.metadata()
        branch = metadata.get("default_branch")
        if not isinstance(branch, str) or not branch:
            raise SourceError("GitHub default branch is unavailable.")
        commit = source.commit(config.source_branch)
        rows, complete = source.tree(commit)
        availability = None
    else:
        branch = source.branch()
        commit = source.commit(config.source_branch)
        rows = source.tree(commit)
        complete = True
        availability = source.available
    errors = []
    if not complete:
        errors.append("Git tree enumeration was truncated or incomplete.")
    counts = {}
    paths = {row["path"] for row in rows if row.get("type") == "blob" and "path" in row}
    for key, path in (("historical_catalogue_records", HISTORICAL_MANIFEST), ("volume_1_catalogue_records", VOLUME_MANIFEST)):
        if path not in paths:
            counts[key] = None
            errors.append(f"Catalogue manifest unavailable: {path}")
            continue
        try:
            content = source.read_metadata(commit, path) if use_remote else source.metadata(commit, path)
            counts[key] = count_catalogue_rows(content, path)
            if counts[key] is None:
                errors.append(f"Catalogue manifest could not be counted: {path}")
        except SourceError:
            counts[key] = None
            errors.append(f"Catalogue manifest could not be read: {path}")
    snapshot = make_snapshot(repo_name, branch, commit, rows, complete and all(v is not None for v in counts.values()),
                             availability, tuple(errors), counts)
    save_snapshot(snapshot, state_dir)
    return snapshot
