"""Primary-package products and selected listing evidence. No title-only identity joins."""
from __future__ import annotations
from dataclasses import dataclass, field, asdict
from decimal import Decimal, InvalidOperation
from pathlib import Path, PurePosixPath
import io
import json
import re
import zipfile
from catalogue_manager.models import repository_path
from catalogue_manager.repositories.source import LocalSource, GitHubSource, SourceError, read_blob
from catalogue_manager.services.inventory import Snapshot, FileRecord

CUSTOMER = "product-assets/customer-packages/"
LISTING = "product-assets/listing-assets/"
CATALOG = "product-data/catalog/catalog.json"
VOLUME = "product-production/volume-1/manifests/volume1-products.json"
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}
CODE = re.compile(r"AAK-[A-Z]{3}-\d{3,4}", re.I)


def _stem(filename: str, kind: str) -> str:
    stem = filename.removesuffix(".zip")
    if kind == "customer":
        stem = re.sub(r"_CUSTOMER_PACKAGE$", "", stem, flags=re.I)
    else:
        stem = re.sub(r"_(SHOPIFY_)?LISTING_PACKAGE$", "", stem, flags=re.I)
    return re.sub(r"_v\d+(?:[._]\d+)*$", "", stem, flags=re.I).casefold()


def _name(stem: str) -> str:
    return re.sub(r"^AAK[_-]", "", stem, flags=re.I).replace("_", " ").replace("-", " ").strip().title()


def _safe_price(value) -> str | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        amount = Decimal(str(value))
        return str(amount) if amount.is_finite() and amount >= 0 else None
    except (InvalidOperation, ValueError):
        return None


@dataclass
class ProductView:
    key: str
    name: str
    code: str | None = None
    slug: str | None = None
    category: str | None = None
    version: str | None = None
    product_type: str | None = None
    namespace: str = "historical"
    planned: bool = False
    customer_path: str | None = None
    listing_path: str | None = None
    customer_size: int | None = None
    listing_size: int | None = None
    customer_oid: str | None = None
    listing_oid: str | None = None
    description: str | None = None
    short_description: str | None = None
    features: list[str] = field(default_factory=list)
    contents: list[str] = field(default_factory=list)
    audience: list[str] = field(default_factory=list)
    use_cases: list[str] = field(default_factory=list)
    specifications: list[str] = field(default_factory=list)
    frameworks: list[str] = field(default_factory=list)
    licence_terms: str | None = None
    seo_title: str | None = None
    seo_description: str | None = None
    variants: list[dict] = field(default_factory=list)
    images: list[dict] = field(default_factory=list)
    evidence: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)


def eligible_products(products: list[ProductView]) -> list[ProductView]:
    """Products suitable for manual registration; planned records remain in the source list."""
    return [product for product in products if not product.planned and bool(product.customer_path)]


def catalogue_category(product: ProductView) -> str:
    return product.category.strip() if isinstance(product.category, str) and product.category.strip() else "Uncategorized"


def _read_metadata(config, commit: str, path: str) -> dict | list | None:
    try:
        if config.source_repository_path:
            content = LocalSource(config.source_repository_path, config.request_timeout_seconds).metadata(commit, path)
        else:
            content = GitHubSource(config.github_repository_owner, config.github_repository_name, config.request_timeout_seconds).read_metadata(commit, path)
        return json.loads(content)
    except (SourceError, ValueError, TypeError):
        return None


def build_products(snapshot: Snapshot, config) -> list[ProductView]:
    """Use only primary package pairs and exact code/path evidence; planned rows remain separate."""
    files = {item.path: item for item in snapshot.files}
    customers = sorted((item for item in snapshot.files if item.path.startswith(CUSTOMER) and item.extension == ".zip"), key=lambda x: x.path)
    listings = { _stem(item.filename, "listing"): item for item in snapshot.files if item.path.startswith(LISTING) and item.extension == ".zip" }
    products = []
    by_customer = {}
    for customer in customers:
        stem = _stem(customer.filename, "customer")
        listing = listings.pop(stem, None)
        product = ProductView(key="package:" + stem, name=_name(stem), customer_path=customer.path,
            customer_size=customer.size_bytes, customer_oid=customer.git_oid,
            listing_path=listing.path if listing else None, listing_size=listing.size_bytes if listing else None,
            listing_oid=listing.git_oid if listing else None,
            version=(re.search(r"_v(\d+(?:\.\d+)*)", customer.filename, re.I).group(1) if re.search(r"_v(\d+(?:\.\d+)*)", customer.filename, re.I) else None),
            evidence=[customer.path] + ([listing.path] if listing else []))
        products.append(product)
        by_customer[customer.path] = product
    # Unmatched listing files are not promoted to products without identity evidence.
    # Their paths remain in the inventory snapshot for manual review.
    catalogue = _read_metadata(config, snapshot.commit, CATALOG)
    if isinstance(catalogue, dict):
        for row in catalogue.get("products", []):
            if not isinstance(row, dict):
                continue
            code = row.get("productCode")
            manifest_path = row.get("manifestPath")
            if not isinstance(code, str) or not isinstance(manifest_path, str) or not CODE.fullmatch(code):
                continue
            manifest = _read_metadata(config, snapshot.commit, manifest_path) if manifest_path in files else None
            package_path = manifest.get("digitalPackage", {}).get("zipPath") if isinstance(manifest, dict) else None
            product = by_customer.get(package_path)
            if product is None:
                # Exact alternate package filename in validated product path can identify the primary package.
                validated_prefix = f"products/{code}/validated/customer-package/"
                exact_names = {item.filename for item in snapshot.files if item.path.startswith(validated_prefix) and item.extension == ".zip"}
                matches = [item for item in products if item.customer_path and PurePosixPath(item.customer_path).name in exact_names]
                product = matches[0] if len(matches) == 1 else None
            if product:
                if product.code and product.code != code:
                    product.conflicts.append("Conflicting product codes in source metadata.")
                    continue
                product.code = code
                product.name = row.get("title") or product.name
                product.slug = row.get("handle") or product.slug
                product.version = row.get("version") or product.version
                product.evidence.append(CATALOG)
                if isinstance(manifest, dict):
                    identity = manifest.get("identity") or {}
                    desc = manifest.get("description") or {}
                    product.category = identity.get("category") or product.category
                    product.product_type = identity.get("productType") or product.product_type
                    product.short_description = desc.get("shortDescription") or product.short_description
                    product.description = desc.get("descriptionHtml") or product.description
                    variants = manifest.get("variants") or []
                    currency = identity.get("currency") or (manifest.get("commercial") or {}).get("baseMarket")
                    for variant in variants:
                        price = _safe_price(variant.get("price"))
                        if price is not None and currency in {"NGN", "GBP", "USD", "EUR"}:
                            product.variants.append({"name": variant.get("licenceName") or variant.get("title"), "sku": variant.get("sku"), "currency": currency, "price": price, "status": "Not Verified", "source": manifest_path})
                    product.evidence.append(manifest_path)
    for product in products:
        if not product.code:
            continue
        listing_json = f"products/{product.code}/validated/listing/{product.code}_SHOPIFY_LISTING.json"
        if listing_json in files:
            data = _read_metadata(config, snapshot.commit, listing_json)
            if isinstance(data, dict):
                apply_listing_json(product, data, listing_json)
    # Standalone media are attached only by exact product-code path segment.
    for product in products:
        if product.code:
            for item in snapshot.files:
                if item.extension in IMAGE_EXTENSIONS and (item.path.startswith(f"products/{product.code}/validated/media/") or item.path.startswith(f"product-assets/media/{product.code}/")):
                    product.images.append({"path": item.path, "filename": item.filename, "oid": item.git_oid, "size": item.size_bytes, "member": None})
    volume = _read_metadata(config, snapshot.commit, VOLUME)
    if isinstance(volume, list):
        for row in volume:
            if not isinstance(row, dict) or not isinstance(row.get("product_code"), str):
                continue
            if row.get("customer_package_expected_path") in files:
                continue
            products.append(ProductView(key="planned:" + row["product_code"], name=row.get("title") or row["product_code"],
                code=row["product_code"], slug=row.get("handle"), category=row.get("primary_category"),
                product_type=row.get("product_type"), namespace="volume_1", planned=True,
                short_description=row.get("brief_description"), evidence=[VOLUME]))
    return products


def inspect_zip(content: bytes, max_expanded: int = 100_000_000, max_members: int = 1000) -> tuple[zipfile.ZipFile, list[zipfile.ZipInfo]]:
    try:
        archive = zipfile.ZipFile(io.BytesIO(content))
        entries = archive.infolist()
        if len(entries) > max_members or sum(x.file_size for x in entries) > max_expanded:
            raise SourceError("Archive exceeds safe inspection limits.")
        for entry in entries:
            repository_path(entry.filename.rstrip("/"))
            if entry.flag_bits & 1 or (entry.external_attr >> 16) & 0o170000 == 0o120000:
                raise SourceError("Archive contains an unsupported member.")
            if entry.compress_size and entry.file_size / entry.compress_size > 200:
                raise SourceError("Archive exceeds decompression ratio limit.")
        return archive, entries
    except (zipfile.BadZipFile, ValueError):
        raise SourceError("Archive cannot be safely inspected.") from None


def enrich_from_listing(product: ProductView, content: bytes) -> ProductView:
    archive, entries = inspect_zip(content)
    result = ProductView(**asdict(product))
    for entry in entries:
        if entry.is_dir():
            continue
        name = PurePosixPath(entry.filename).name
        lower = name.lower()
        if entry.file_size > 1_000_000:
            continue
        if lower.endswith("_shopify_listing.json"):
            try:
                data = json.loads(archive.read(entry))
            except (ValueError, RuntimeError):
                continue
            apply_listing_json(result, data, result.listing_path + "::" + entry.filename)
        elif (lower.endswith("_shopify_listing.md") or lower.endswith("_shopify_listing_copy.md")) and not result.description:
            try:
                copy = archive.read(entry).decode("utf-8")
            except (UnicodeError, RuntimeError):
                continue
            result.description = copy
            result.short_description = result.short_description or extract_short_description(copy)
            sections = markdown_sections(copy)
            result.contents = sections.get("what is included", sections.get("package contents", result.contents))
            result.audience = sections.get("designed for", sections.get("intended audience", result.audience))
            result.use_cases = sections.get("problems addressed", result.use_cases)
            result.evidence.append(result.listing_path + "::" + entry.filename)
        elif lower.endswith("_shopify_listing_copy.json"):
            try:
                data = json.loads(archive.read(entry))
            except (ValueError, RuntimeError):
                continue
            if isinstance(data, dict):
                apply_listing_json(result, data, result.listing_path + "::" + entry.filename)
                if isinstance(data.get("listing"), str) and not result.description:
                    result.description = data["listing"]
                    result.short_description = result.short_description or extract_short_description(result.description)
        elif lower == "listing-copy.md":
            try:
                copy = archive.read(entry).decode("utf-8")
            except (UnicodeError, RuntimeError):
                continue
            match = re.search(r"(?im)^\*{0,2}Product code:\*{0,2}\s*(AAK-[A-Z]{3}-\d{3,4})\b", copy)
            if not match:
                match = re.search(r"(?im)^#\s+(AAK-[A-Z]{3}-\d{3,4})\b", copy)
            if match:
                discovered = match.group(1).upper()
                if result.code and result.code != discovered:
                    result.conflicts.append("Listing copy code conflicts with existing product identity.")
                    continue
                else:
                    result.code = discovered
            result.description = copy
            title_match = re.match(r"^#\s+([^\n]+)", copy)
            if title_match:
                result.name = title_match.group(1).strip()
            result.short_description = result.short_description or extract_short_description(copy)
            sections = markdown_sections(copy)
            result.features = sections.get("features", result.features)
            result.contents = sections.get("what is included", sections.get("package contents", result.contents))
            result.audience = sections.get("designed for", sections.get("intended audience", result.audience))
            result.use_cases = sections.get("use cases", sections.get("problems addressed", result.use_cases))
            result.specifications = sections.get("technical specifications", result.specifications)
            result.frameworks = sections.get("applicable frameworks", result.frameworks)
            version_match = re.search(r"(?im)^\*{0,2}Version:\*{0,2}\s*([^\n*]+)", copy)
            if version_match:
                result.version = version_match.group(1).strip() or result.version
            type_match = re.search(r"(?im)^\*{0,2}Product type:\*{0,2}\s*([^\n*]+)", copy)
            if type_match:
                result.product_type = type_match.group(1).strip() or result.product_type
            parse_text_prices(result, copy, result.listing_path + "::" + entry.filename)
            result.evidence.append(result.listing_path + "::" + entry.filename)
        elif lower == "product-data.json":
            try:
                data = json.loads(archive.read(entry))
            except (ValueError, RuntimeError):
                continue
            code = data.get("code") or data.get("product_code")
            if isinstance(code, str) and CODE.fullmatch(code):
                if result.code and result.code != code:
                    result.conflicts.append("Product data code conflicts with existing product identity.")
                    continue
                result.code = code
            result.name = data.get("title") or result.name
            result.slug = data.get("handle") or result.slug
            result.version = data.get("version") or result.version
            result.product_type = data.get("product_type") or result.product_type
            collections = data.get("collections") or []
            if collections:
                result.category = next((c for c in collections if c != "All Digital Products"), collections[0])
            apply_variants(result, data.get("variants"), result.listing_path + "::" + entry.filename, data.get("currency"))
            result.evidence.append(result.listing_path + "::" + entry.filename)
        elif lower == "seo.json":
            try:
                data = json.loads(archive.read(entry))
            except (ValueError, RuntimeError):
                continue
            result.seo_title = data.get("title") or result.seo_title
            result.seo_description = data.get("meta_description") or result.seo_description
            result.evidence.append(result.listing_path + "::" + entry.filename)
        elif lower in {"licence-options.md", "licence-summary.md"}:
            try:
                terms = archive.read(entry).decode("utf-8")
            except (UnicodeError, RuntimeError):
                continue
            result.licence_terms = terms
            result.evidence.append(result.listing_path + "::" + entry.filename)
            parse_text_prices(result, terms, result.listing_path + "::" + entry.filename)
        elif lower == "listing-manifest.json" and not result.code:
            try:
                data = json.loads(archive.read(entry))
            except (ValueError, RuntimeError):
                continue
            code = data.get("product_code") if isinstance(data, dict) else None
            if isinstance(code, str) and CODE.fullmatch(code):
                result.code = code
                result.evidence.append(result.listing_path + "::" + entry.filename)
        elif lower == "shopify_description_html.txt" and not result.description:
            try:
                result.description = archive.read(entry).decode("utf-8")
                result.evidence.append(result.listing_path + "::" + entry.filename)
            except (UnicodeError, RuntimeError):
                pass
        elif lower.endswith("_variants_and_pricing.json"):
            try:
                data = json.loads(archive.read(entry))
            except (ValueError, RuntimeError):
                continue
            variants = data if isinstance(data, list) else data.get("variants") if isinstance(data, dict) else None
            apply_variants(result, variants, result.listing_path + "::" + entry.filename)
            result.evidence.append(result.listing_path + "::" + entry.filename)
        elif lower.endswith("_seo_and_classification.json"):
            try:
                data = json.loads(archive.read(entry))
            except (ValueError, RuntimeError):
                continue
            result.seo_title = data.get("seo_title") or data.get("title") or result.seo_title
            result.seo_description = data.get("meta_description") or result.seo_description
            collections = data.get("recommended_collections") or data.get("collections") or []
            if collections:
                result.category = next((c for c in collections if c != "All Digital Products"), collections[0])
            result.evidence.append(result.listing_path + "::" + entry.filename)
        elif lower in {"collections-and-tags.json", "product-field-map.json"}:
            try:
                data = json.loads(archive.read(entry))
            except (ValueError, RuntimeError):
                continue
            collections = data.get("collections") or data.get("recommended_collections") or ([data["desired_category_label"]] if isinstance(data.get("desired_category_label"), str) else [])
            if collections:
                result.category = next((c for c in collections if c != "All Digital Products"), collections[0])
            result.evidence.append(result.listing_path + "::" + entry.filename)
    if not result.short_description and result.description:
        result.short_description = extract_short_description(result.description)
    result.variants = normalise_variants(result.variants)
    result.evidence = list(dict.fromkeys(result.evidence))
    result.images = list(result.images)
    for entry in entries:
        if PurePosixPath(entry.filename).suffix.lower() in IMAGE_EXTENSIONS and not entry.is_dir():
            if not any(image.get("filename") == PurePosixPath(entry.filename).name for image in result.images):
                result.images.append({"path": result.listing_path, "filename": PurePosixPath(entry.filename).name,
                    "oid": result.listing_oid, "size": entry.file_size, "member": entry.filename})
    return result


def read_archive_member(content: bytes, member: str, max_bytes: int = 15_000_000) -> bytes:
    archive, entries = inspect_zip(content)
    matching = [entry for entry in entries if entry.filename == member]
    if len(matching) != 1 or matching[0].file_size > max_bytes:
        raise SourceError("Archive member unavailable or exceeds size limit.")
    data = archive.read(matching[0])
    if len(data) != matching[0].file_size:
        raise SourceError("Archive member size verification failed.")
    return data

def apply_listing_json(product: ProductView, data: dict, source_path: str) -> None:
    identity = data.get("product") or data
    code = identity.get("code") or identity.get("product_code")
    if code and product.code and code != product.code:
        product.conflicts.append("Listing code conflicts with existing product identity.")
        return
    if code and CODE.fullmatch(code):
        product.code = code
    product.name = (identity.get("title") or product.name).split(" | ")[0]
    product.slug = identity.get("handle") or product.slug
    product.product_type = identity.get("product_type") or product.product_type
    product.version = identity.get("version") or product.version
    product.description = identity.get("body_markdown") or product.description
    product.short_description = identity.get("positioning") or identity.get("summary") or product.short_description
    if product.description:
        product.short_description = product.short_description or extract_short_description(product.description)
        sections = markdown_sections(product.description)
        product.features = sections.get("features", product.features)
        product.contents = sections.get("what is included", sections.get("package contents", product.contents))
        product.audience = sections.get("intended audience", product.audience)
        product.use_cases = sections.get("use cases", sections.get("problems addressed", product.use_cases))
        product.specifications = sections.get("technical specifications", sections.get("delivery and software", product.specifications))
        product.frameworks = sections.get("applicable frameworks", product.frameworks)
        if "licence options" in sections:
            product.licence_terms = "\n".join(sections["licence options"])
    product.contents = as_lines(identity.get("package_contents")) or product.contents
    product.audience = as_lines(identity.get("target_users")) or product.audience
    product.use_cases = as_lines(identity.get("problems_addressed")) or product.use_cases
    product.features = as_lines(identity.get("features")) or product.features
    product.specifications = as_lines(identity.get("formats")) + as_lines(identity.get("software")) or product.specifications
    product.licence_terms = "\n".join(as_lines(identity.get("licences"))) or product.licence_terms
    product.seo_title = (data.get("seo") or {}).get("title") or product.seo_title
    product.seo_description = (data.get("seo") or {}).get("meta_description") or product.seo_description
    collections = data.get("collections") or ([data["collection"]] if isinstance(data.get("collection"), str) else [])
    if collections:
        product.category = next((c for c in collections if c != "All Digital Products"), collections[0])
    apply_variants(product, data.get("variants") or identity.get("licences"), source_path)
    product.evidence.append(source_path)


def markdown_sections(text: str) -> dict[str, list[str]]:
    """Preserve source wording while collecting explicitly headed sections."""
    sections: dict[str, list[str]] = {}
    active = None
    for line in text.splitlines():
        if line.startswith("## "):
            active = line[3:].strip().casefold()
            sections.setdefault(active, [])
        elif active and line.strip():
            sections[active].append(line)
    return sections


def parse_text_prices(product: ProductView, text: str, source_path: str) -> None:
    currency_signs = {"£": "GBP", "$": "USD", "€": "EUR", "₦": "NGN"}
    pattern = r"(Professional|Single Organisation|Consultant)\s*[:–—-]?\s*(£|\$|€|₦|GBP|USD|EUR|NGN)\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)\s*(?:[,;]|[-–—])?\s*(?:SKU\s*)?(AAK-[A-Z]{3}-\d{3,4}-[A-Z]+)?"
    for name, symbol, amount, sku in re.findall(pattern, text, flags=re.I):
        currency = currency_signs.get(symbol, symbol.upper())
        price = _safe_price(amount.replace(",", ""))
        if price is None:
            continue
        if sku and product.code and not sku.upper().startswith(product.code.upper() + "-"):
            continue
        # A variant SKU can be taken only from an explicit source variant with the same name.
        matching = [v for v in product.variants if (v.get("name") or "").casefold() == name.casefold()]
        matching_skus = {v.get("sku") for v in matching if v.get("sku")}
        associated_sku = sku.upper() if sku else next(iter(matching_skus)) if len(matching_skus) == 1 else None
        item = {"name": name, "sku": associated_sku, "currency": currency, "price": price,
                "status": "Not Verified", "source": source_path}
        product.variants = [v for v in product.variants if not (v.get("currency") is None and v.get("price") == price and (v.get("name") or "").casefold() == name.casefold() and (v.get("sku") == associated_sku or not v.get("sku")))]
        if not any(v.get("sku") == associated_sku and v.get("currency") == currency and v.get("price") == price and (v.get("name") or "").casefold() == name.casefold() for v in product.variants):
            product.variants.append(item)


def extract_short_description(markdown: str) -> str | None:
    """Return the first substantive source paragraph, unchanged."""
    for line in markdown.splitlines():
        candidate = line.strip()
        if (len(candidate) >= 40 and not candidate.startswith(("#", "-", "* ", "1."))
                and not re.match(r"(?i)^\*{0,2}(product code|version|handle|product type|vendor):", candidate)
                and not re.search(r"(Professional|Consultant)\s*[-:]?\s*[£$€₦]", candidate, re.I)):
            return candidate
    return None


def as_lines(value) -> list[str]:
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, list):
        return [item for item in value if isinstance(item, str) and item.strip()]
    return []


def apply_variants(product: ProductView, variants, source_path: str, default_currency=None) -> None:
    if not isinstance(variants, list):
        return
    for variant in variants:
        if not isinstance(variant, dict):
            continue
        sku = variant.get("sku")
        if not isinstance(sku, str) or (product.code and not sku.upper().startswith(product.code.upper() + "-")):
            continue
        fields = [("price_gbp", "GBP"), ("price_ngn", "NGN"), ("price_usd", "USD"), ("price_eur", "EUR")]
        if not any(variant.get(field) is not None for field, _ in fields):
            fields.append(("price", variant.get("currency") or default_currency))
        for field, currency in fields:
            price = _safe_price(variant.get(field))
            if price is None:
                continue
            if currency is not None and currency not in {"GBP", "NGN", "USD", "EUR"}:
                continue
            item = {"name": variant.get("title") or variant.get("name") or variant.get("licence"), "sku": sku,
                    "currency": currency, "price": price, "status": "Not Verified", "source": source_path}
            if not any(v.get("sku") == sku and v.get("currency") == currency and v.get("price") == price for v in product.variants):
                product.variants.append(item)


def normalise_variants(variants: list[dict]) -> list[dict]:
    """Deduplicate equal source amounts while retaining real price conflicts."""
    def key(item):
        try:
            amount = Decimal(str(item.get("price")))
        except (InvalidOperation, TypeError):
            amount = None
        identity = item.get("sku") or "name:" + str(item.get("name") or "")
        return identity, amount
    known = {(key(item), item.get("currency")) for item in variants if item.get("currency")}
    result = []
    seen = set()
    for item in variants:
        signature = (key(item), item.get("currency"))
        if not item.get("currency") and any(k == signature[0] for k, _ in known):
            continue
        if signature not in seen:
            result.append(item)
            seen.add(signature)
    return result
