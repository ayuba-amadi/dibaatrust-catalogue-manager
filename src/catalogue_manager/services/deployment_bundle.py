"""Small, immutable release catalogue; no runtime cache or customer archives."""
from __future__ import annotations
from pathlib import Path
import json
import re
from catalogue_manager.models import repository_path
from catalogue_manager.repositories.source import SourceError
from catalogue_manager.services.product_catalogue import ProductView
from catalogue_manager.services.catalogue_cache import thumbnail_path


def load_bundle(bundle_dir: Path) -> tuple[str, list[ProductView], dict[str, str]]:
    try:
        data = json.loads((bundle_dir / "catalogue.json").read_text(encoding="utf-8"))
        if data.get("schema_version") != 1 or not re.fullmatch(r"[0-9a-f]{40}", data["source_commit"]):
            raise ValueError()
        products = [ProductView(**row) for row in data["products"]]
        packaged = [product for product in products if not product.planned]
        if len(packaged) != 59 or len({product.key for product in products}) != len(products):
            raise ValueError()
        for product in packaged:
            repository_path(product.customer_path)
            if product.listing_path:
                repository_path(product.listing_path)
            if product.images and not thumbnail_path(bundle_dir, product.key).is_file():
                raise ValueError()
        processed = data["processed_listings"]
        if not isinstance(processed, dict) or sum(processed.get(product.key) == product.listing_oid for product in packaged if product.listing_oid) != 58:
            raise ValueError()
        return data["source_commit"], products, processed
    except (OSError, ValueError, KeyError, TypeError):
        raise SourceError("Deployment catalogue is missing or invalid.") from None
