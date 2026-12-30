"""Evidence-conservative repository inventory and local snapshot storage."""
from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from enum import StrEnum
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
from typing import Any
from catalogue_manager.models import repository_path
from catalogue_manager.repositories.source import SourceError


class Classification(StrEnum):
    CUSTOMER_PACKAGE = "CUSTOMER_PACKAGE"
    LISTING_PACKAGE = "LISTING_PACKAGE"
    PRODUCT_IMAGE = "PRODUCT_IMAGE"
    PRODUCT_METADATA = "PRODUCT_METADATA"
    PRICING_RECORD = "PRICING_RECORD"
    LICENCE_RECORD = "LICENCE_RECORD"
    QA_EVIDENCE = "QA_EVIDENCE"
    MASTER_CATALOGUE = "MASTER_CATALOGUE"
    PRODUCTION_WORKSPACE = "PRODUCTION_WORKSPACE"
    OTHER = "OTHER"
    UNCLASSIFIED = "UNCLASSIFIED"


CODE = re.compile(r"(?<![A-Z0-9])AAK-[A-Z]{3}-\d{3,4}(?!\d)", re.I)
IMAGES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".avif"}
METADATA = {".json", ".jsonl", ".csv", ".yaml", ".yml"}


def classify(path: str) -> tuple[Classification, str, str | None, str, bool]:
    repository_path(path)
    low = path.lower()
    name = PurePosixPath(low).name
    suffix = PurePosixPath(low).suffix
    namespace = "volume_1" if low.startswith("product-production/volume-1/") else ("historical" if low.startswith(("product-data/", "products/")) else None)
    codes = {match.upper() for match in CODE.findall(path)}
    code = next(iter(codes)) if len(codes) == 1 else None
    # A code in the exact path is evidence, but a filename resemblance alone is not proof of package readiness.
    if suffix == ".zip":
        if "customer_package" in name or "customer-package" in name:
            kind = Classification.CUSTOMER_PACKAGE
        elif "listing_package" in name or "shopify_listing_package" in name or "listing-package" in name or low.startswith("product-assets/listing-assets/"):
            kind = Classification.LISTING_PACKAGE
        else:
            kind = Classification.UNCLASSIFIED
    elif low.startswith("product-assets/") and suffix in IMAGES:
        kind = Classification.PRODUCT_IMAGE
    elif low.startswith("product-production/master-catalogues/") or "master_catalogue" in name or "master_catalog" in name:
        kind = Classification.MASTER_CATALOGUE
    elif "licen" in name and suffix in METADATA | {".md"}:
        kind = Classification.LICENCE_RECORD
    elif "pric" in name and suffix in METADATA | {".md"}:
        kind = Classification.PRICING_RECORD
    elif ("qa" in name or "validation" in name or "audit" in name) and suffix in METADATA | {".md", ".pdf"}:
        kind = Classification.QA_EVIDENCE
    elif low.startswith(("product-data/", "product-production/volume-1/manifests/")) and suffix in METADATA:
        kind = Classification.PRODUCT_METADATA
    elif low.startswith("product-production/volume-1/"):
        kind = Classification.PRODUCTION_WORKSPACE
    elif suffix in IMAGES and low.startswith(("products/", "product-data/")):
        kind = Classification.PRODUCT_IMAGE
    elif low.startswith(("product-assets/", "products/", "product-data/", "package-audit/")):
        kind = Classification.UNCLASSIFIED
    else:
        kind = Classification.OTHER
    review = kind == Classification.UNCLASSIFIED or (kind in {Classification.CUSTOMER_PACKAGE, Classification.LISTING_PACKAGE} and code is None)
    confidence = "high" if kind not in {Classification.UNCLASSIFIED, Classification.OTHER} else "low"
    return kind, confidence, namespace, code, review


@dataclass(frozen=True)
class FileRecord:
    repository: str
    branch: str
    commit: str
    path: str
    filename: str
    extension: str
    classification: str
    size_bytes: int | None
    git_oid: str | None
    product_code: str | None
    namespace: str | None
    availability: str
    confidence: str
    evidence: str
    verification: str
    manual_review: bool
    # Git OID is intentionally not represented as a file SHA-256 checksum.


@dataclass(frozen=True)
class Snapshot:
    snapshot_id: str
    repository: str
    branch: str
    commit: str
    timestamp_utc: str
    complete: bool
    files: tuple[FileRecord, ...]
    metrics: dict[str, int | None]
    errors: tuple[str, ...]


def make_snapshot(repository: str, branch: str, commit: str, rows: list[dict[str, Any]],
                  complete: bool, availability=None, errors: tuple[str, ...] = (),
                  catalogue_counts: dict[str, int | None] | None = None) -> Snapshot:
    records = []
    seen = set()
    problems = list(errors)
    for row in rows:
        if row.get("type") != "blob":
            continue
        try:
            path = repository_path(row["path"])
            if path in seen:
                problems.append("Duplicate repository file path detected.")
                complete = False
                continue
            seen.add(path)
            size = row.get("size")
            if size is not None and (not isinstance(size, int) or size < 0):
                raise ValueError()
            kind, confidence, namespace, code, review = classify(path)
            present = "remote" if availability is None else ("local" if availability(path) else "sparse_unavailable")
            records.append(FileRecord(repository, branch, commit, path, PurePosixPath(path).name,
                PurePosixPath(path).suffix.lower(), kind.value, size, row.get("sha"), code,
                namespace, present, confidence, "path and Git tree metadata", "path_verified", review))
        except (KeyError, ValueError, TypeError):
            problems.append("Invalid repository file metadata or path detected.")
            complete = False
    counts = Counter(record.classification for record in records)
    metrics: dict[str, int | None] = {
        "repository_files": len(records),
        "customer_packages": counts[Classification.CUSTOMER_PACKAGE],
        "listing_packages": counts[Classification.LISTING_PACKAGE],
        "product_images": counts[Classification.PRODUCT_IMAGE],
        "metadata_files": counts[Classification.PRODUCT_METADATA],
        "pricing_records": counts[Classification.PRICING_RECORD],
        "licence_records": counts[Classification.LICENCE_RECORD],
        "qa_evidence": counts[Classification.QA_EVIDENCE],
        "master_catalogue_documents": counts[Classification.MASTER_CATALOGUE],
        "unclassified_assets": counts[Classification.UNCLASSIFIED],
        "manual_review": sum(record.manual_review for record in records),
        "production_workspaces": len({record.path.split("/")[3] for record in records if record.path.startswith("product-production/volume-1/product-workspaces/") and len(record.path.split("/")) > 4}),
        "historical_catalogue_records": None,
        "volume_1_catalogue_records": None,
        "unique_products": len({(record.namespace, record.product_code) for record in records if record.namespace and record.product_code}),
        "planned_products": None,
        "verified_completed_products": None,
        "commercially_approved_products": None,
        "migration_ready_products": None,
    }
    if catalogue_counts:
        metrics.update(catalogue_counts)
    timestamp = datetime.now(timezone.utc).isoformat()
    identifier = hashlib.sha256(f"{repository}:{commit}:{timestamp}".encode()).hexdigest()[:20]
    return Snapshot(identifier, repository, branch, commit, timestamp, complete, tuple(records), metrics, tuple(dict.fromkeys(problems)))


def save_snapshot(snapshot: Snapshot, state_dir: Path) -> Path:
    state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = state_dir / "inventory.json"
    temp = state_dir / "inventory.json.tmp"
    temp.write_text(json.dumps(asdict(snapshot), ensure_ascii=False), encoding="utf-8")
    temp.chmod(0o600)
    temp.replace(path)
    return path


def load_snapshot(state_dir: Path) -> Snapshot | None:
    path = state_dir / "inventory.json"
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        files = tuple(FileRecord(**item) for item in data.pop("files"))
        data["errors"] = tuple(data["errors"])
        return Snapshot(files=files, **data)
    except (OSError, ValueError, TypeError, KeyError):
        raise SourceError("Stored inventory snapshot is invalid.") from None


def count_catalogue_rows(content: bytes, path: str) -> int | None:
    """Count explicit records in an individual JSON or CSV manifest, with no inferred completion."""
    import csv
    import io
    try:
        if path.endswith(".csv"):
            return sum(1 for row in csv.DictReader(io.StringIO(content.decode("utf-8"))) if any(row.values()))
        data = json.loads(content)
        if isinstance(data, list):
            return len(data)
        if isinstance(data, dict):
            for key in ("products", "records", "catalogue"):
                if isinstance(data.get(key), list):
                    return len(data[key])
    except (UnicodeError, ValueError, TypeError):
        return None
    return None


def filter_files(files: tuple[FileRecord, ...], search: str = "", classification: str = "All",
                 extension: str = "All", namespace: str = "All", availability: str = "All") -> list[FileRecord]:
    search = search.casefold().strip()
    return [item for item in files if (not search or search in item.path.casefold())
            and (classification == "All" or item.classification == classification)
            and (extension == "All" or item.extension == extension)
            and (namespace == "All" or item.namespace == namespace)
            and (availability == "All" or item.availability == availability)]
