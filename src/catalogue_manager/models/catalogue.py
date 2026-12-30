"""Source-faithful typed records. Unknown values remain None."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import StrEnum
from pathlib import PurePosixPath
import re


class Namespace(StrEnum):
    HISTORICAL = "historical"
    VOLUME_1 = "volume_1"


class Status(StrEnum):
    UNKNOWN = "unknown"
    PENDING = "pending"
    VERIFIED = "verified"
    REJECTED = "rejected"


class PackageType(StrEnum):
    CUSTOMER = "customer"
    LISTING = "listing"


def repository_path(value: str) -> str:
    if not value or "\\" in value or "\x00" in value:
        raise ValueError("A safe repository-relative path is required.")
    path = PurePosixPath(value)
    if path.is_absolute() or any(part in {".", ".."} for part in value.split("/")) or ":" in value.split("/")[0]:
        raise ValueError("A safe repository-relative path is required.")
    return value


@dataclass(frozen=True)
class ProductIdentity:
    internal_id: str
    namespace: Namespace
    product_code: str
    name: str | None = None
    slug: str | None = None
    category: str | None = None
    subcategory: str | None = None
    version: str | None = None

    def __post_init__(self) -> None:
        if not self.internal_id.strip() or not self.product_code.strip():
            raise ValueError("Internal identity and product code are required.")
        if not isinstance(self.namespace, Namespace):
            raise ValueError("A valid source catalogue namespace is required.")

    @property
    def source_key(self) -> tuple[Namespace, str]:
        return (self.namespace, self.product_code)


@dataclass(frozen=True)
class ProductDescription:
    short_description: str | None = None
    full_description: str | None = None
    features: tuple[str, ...] = ()
    benefits: tuple[str, ...] = ()
    included_deliverables: tuple[str, ...] = ()
    intended_audience: tuple[str, ...] = ()
    usage_information: str | None = None
    technical_specifications: tuple[str, ...] = ()


@dataclass(frozen=True)
class Licence:
    licence_id: str
    name: str | None = None
    sku: str | None = None
    terms: str | None = None
    restrictions: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.licence_id.strip():
            raise ValueError("Licence identifier is required.")


@dataclass(frozen=True)
class Price:
    currency_code: str
    licence_id: str
    amount: Decimal | None = None
    approval_status: Status = Status.UNKNOWN
    source_provenance: "SourceProvenance | None" = None

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[A-Z]{3}", self.currency_code):
            raise ValueError("Currency must be a three-letter uppercase code.")
        if not self.licence_id.strip():
            raise ValueError("Licence identifier is required.")
        if self.amount is not None:
            if not isinstance(self.amount, Decimal) or not self.amount.is_finite() or self.amount < 0:
                raise ValueError("Price must be a nonnegative finite Decimal or None.")


@dataclass(frozen=True)
class MediaAsset:
    asset_id: str
    product_id: str
    asset_type: str
    relative_path: str
    filename: str
    archive_member_path: str | None = None
    mime_type: str | None = None
    file_size: int | None = None
    checksum: str | None = None
    availability_status: Status = Status.UNKNOWN

    def __post_init__(self) -> None:
        repository_path(self.relative_path)
        if self.archive_member_path is not None:
            repository_path(self.archive_member_path)
        if self.file_size is not None and self.file_size < 0:
            raise ValueError("File size cannot be negative.")


@dataclass(frozen=True)
class ProductPackage:
    package_id: str
    product_id: str
    package_type: PackageType
    version: str | None
    relative_path: str
    filename: str
    file_size: int | None = None
    sha256: str | None = None
    integrity_status: Status = Status.UNKNOWN
    source_commit: str | None = None

    def __post_init__(self) -> None:
        if not self.package_id.strip() or not self.product_id.strip():
            raise ValueError("Package and product identities are required.")
        if not isinstance(self.package_type, PackageType):
            raise ValueError("Valid package type is required.")
        repository_path(self.relative_path)
        if self.filename != PurePosixPath(self.relative_path).name or not self.filename.lower().endswith(".zip"):
            raise ValueError("Package filename must match its ZIP reference.")
        if self.file_size is not None and self.file_size < 0:
            raise ValueError("File size cannot be negative.")
        if self.sha256 is not None and not re.fullmatch(r"[0-9a-fA-F]{64}", self.sha256):
            raise ValueError("SHA-256 must be 64 hexadecimal characters.")


@dataclass(frozen=True)
class MigrationRecord:
    product_id: str
    target_product_id: str | None = None
    target_slug: str | None = None
    target_url: str | None = None
    migration_status: Status = Status.UNKNOWN
    review_status: Status = Status.UNKNOWN
    publication_status: Status = Status.UNKNOWN
    last_verification_date: date | None = None
    notes: str | None = None


@dataclass(frozen=True)
class SourceProvenance:
    repository: str
    branch: str
    commit: str | None
    file_path: str
    field_name: str
    archive_member_path: str | None = None
    verification_status: Status = Status.UNKNOWN

    def __post_init__(self) -> None:
        repository_path(self.file_path)
        if self.archive_member_path is not None:
            repository_path(self.archive_member_path)


@dataclass(frozen=True)
class ProductRecord:
    identity: ProductIdentity
    description: ProductDescription = field(default_factory=ProductDescription)
    licences: tuple[Licence, ...] = ()
    prices: tuple[Price, ...] = ()
    media: tuple[MediaAsset, ...] = ()
    packages: tuple[ProductPackage, ...] = ()
    migration: MigrationRecord | None = None
    provenance: tuple[SourceProvenance, ...] = ()

    def __post_init__(self) -> None:
        ids = [licence.licence_id for licence in self.licences]
        if len(ids) != len(set(ids)):
            raise ValueError("Licence variants must have distinct identifiers.")
        if any(price.licence_id not in ids for price in self.prices):
            raise ValueError("Prices must reference a preserved licence variant.")
