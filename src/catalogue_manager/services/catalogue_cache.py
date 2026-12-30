"""Sequential, checkpointed listing extraction and private thumbnail cache."""
from __future__ import annotations

from dataclasses import asdict
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import json
import os

from catalogue_manager.repositories.source import SourceError, read_blob
from catalogue_manager.services.product_catalogue import ProductView, build_products, enrich_from_listing, inspect_zip, read_archive_member
from catalogue_manager.services.inventory import Snapshot


def thumbnail_path(state_dir: Path, product_key: str) -> Path:
    return state_dir / "thumbnails" / (sha256(product_key.encode()).hexdigest() + ".png")


def _atomic_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temp = path.with_suffix(".json.tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    temp.chmod(0o600)
    os.replace(temp, path)


def _write_thumbnail(state_dir: Path, product: ProductView, listing_bytes: bytes | None, config) -> bool:
    if not product.images:
        return False
    from PIL import Image, ImageOps, UnidentifiedImageError
    Image.MAX_IMAGE_PIXELS = 20_000_000
    preferred = sorted(product.images, key=lambda x: (0 if "hero" in x["filename"].lower() else 1 if "cover" in x["filename"].lower() else 2, x["filename"]))
    for image in preferred:
        try:
            if image["member"]:
                if listing_bytes is None:
                    continue
                content = read_archive_member(listing_bytes, image["member"])
            else:
                content = read_blob(config, image["oid"], image["size"])
            with Image.open(BytesIO(content)) as source:
                if source.width * source.height > Image.MAX_IMAGE_PIXELS:
                    continue
                thumb = ImageOps.exif_transpose(source)
                thumb.thumbnail((320, 320))
                target = thumbnail_path(state_dir, product.key)
                target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                temp = target.with_suffix(".png.tmp")
                thumb.convert("RGB").save(temp, format="PNG", optimize=True)
                temp.chmod(0o600)
                temp.replace(target)
                return True
        except (SourceError, OSError, ValueError, UnidentifiedImageError):
            continue
    return False


def process_listings(snapshot: Snapshot, config, state_dir: Path, progress=None) -> dict:
    """Process each matched ZIP exactly once per OID, bounded to one in-memory ZIP."""
    if config.environment != "local":
        raise SourceError("Hosted catalogue processing is disabled.")
    path = state_dir / "products.json"
    try:
        old = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except (OSError, ValueError):
        old = {}
    if old.get("commit") == snapshot.commit and isinstance(old.get("processed_listings"), dict):
        products = [ProductView(**row) for row in old["products"]]
        processed = dict(old["processed_listings"])
        errors = dict(old.get("processing_errors", {}))
    else:
        products = build_products(snapshot, config)
        processed = {}
        errors = {}
    total = sum(bool(p.listing_oid) and not p.planned for p in products)
    completed = sum(processed.get(p.key) == p.listing_oid for p in products if p.listing_oid)
    for index, product in enumerate(products):
        if product.planned or not product.listing_oid or processed.get(product.key) == product.listing_oid:
            continue
        listing_bytes = None
        try:
            listing_bytes = read_blob(config, product.listing_oid, product.listing_size)
            enriched = enrich_from_listing(product, listing_bytes)
            products[index] = enriched
            if not thumbnail_path(state_dir, enriched.key).exists():
                _write_thumbnail(state_dir, enriched, listing_bytes, config)
            processed[product.key] = product.listing_oid
            errors.pop(product.key, None)
            completed += 1
        except SourceError as exc:
            errors[product.key] = str(exc)
        finally:
            listing_bytes = None
            _atomic_json(path, {"commit": snapshot.commit, "products": [asdict(p) for p in products],
                                "processed_listings": processed, "processing_errors": errors})
            if progress:
                progress(completed, total, product.key, errors.get(product.key))
    # The unpaired customer product can still use exact-path standalone media.
    for product in products:
        if not product.planned and product.images and not thumbnail_path(state_dir, product.key).exists():
            _write_thumbnail(state_dir, product, None, config)
    return {"products": products, "processed": processed, "errors": errors, "total": total}


def investigate_unmatched(snapshot: Snapshot, config, state_dir: Path) -> dict:
    """Inspect one differently named listing ZIP for explicit product code evidence."""
    from catalogue_manager.services.product_catalogue import CODE, LISTING, inspect_zip
    product_cache = json.loads((state_dir / "products.json").read_text(encoding="utf-8"))
    assigned = {row.get("listing_path") for row in product_cache["products"] if row.get("listing_path")}
    unpaired = [item for item in snapshot.files if item.path.startswith(LISTING) and item.extension == ".zip" and item.path not in assigned]
    results = []
    for item in unpaired:
        codes = set()
        inspected = []
        content = read_blob(config, item.git_oid, item.size_bytes)
        archive, entries = inspect_zip(content)
        for entry in entries:
            if entry.is_dir() or entry.file_size > 1_000_000:
                continue
            name = Path(entry.filename).name.lower()
            if not name.endswith((".json", ".md", ".txt")):
                continue
            inspected.append(entry.filename)
            try:
                text = archive.read(entry).decode("utf-8")
            except (UnicodeError, RuntimeError):
                continue
            if name.endswith(".json"):
                try:
                    data = json.loads(text)
                except ValueError:
                    continue
                if isinstance(data, dict):
                    explicit = data.get("product_code") or data.get("code")
                    if not explicit and isinstance(data.get("product"), dict):
                        explicit = data["product"].get("code")
                    if isinstance(explicit, str) and CODE.fullmatch(explicit):
                        codes.add(explicit.upper())
            else:
                import re
                for match in re.findall(r"(?im)^\*{0,2}Product code:\*{0,2}\s*(AAK-[A-Z]{3}-\d{3,4})\b", text):
                    codes.add(match.upper())
        candidates = [row for row in product_cache["products"] if row.get("customer_path") and row.get("code") in codes]
        if len(codes) == 1 and len(candidates) == 1 and candidates[0].get("listing_path") is None:
            candidate = candidates[0]
            candidate["listing_path"] = item.path
            candidate["listing_oid"] = item.git_oid
            candidate["listing_size"] = item.size_bytes
            candidate["evidence"].append(item.path + " (explicit listing product code)")
            decision = "matched_by_explicit_code"
        else:
            decision = "unmatched_insufficient_identity_evidence"
        results.append({"path": item.path, "git_oid": item.git_oid, "explicit_codes": sorted(codes),
                        "inspected_text_members": inspected, "decision": decision})
    _atomic_json(state_dir / "unmatched_listing.json", {"commit": snapshot.commit, "results": results})
    if any(row["decision"] == "matched_by_explicit_code" for row in results):
        _atomic_json(state_dir / "products.json", product_cache)
    return {"results": results}
