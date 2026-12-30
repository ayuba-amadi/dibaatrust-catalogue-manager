import io
import json
import zipfile
from pathlib import Path
from unittest.mock import patch
from PIL import Image
from catalogue_manager.config import AppConfig
from catalogue_manager.services.catalogue_cache import process_listings, thumbnail_path
from catalogue_manager.services.inventory import make_snapshot
from catalogue_manager.services.product_catalogue import ProductView


def _listing_bytes():
    image = io.BytesIO()
    Image.new("RGB", (640, 480), (86, 50, 180)).save(image, format="PNG")
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("listing/listing-copy.md", "# Example Product\n\nProduct code: AAK-AIG-017\n\nA substantive description of this product and its purpose.")
        archive.writestr("listing/hero.png", image.getvalue())
    return output.getvalue()


def test_sequential_processing_checkpoint_and_resume(tmp_path):
    snapshot = make_snapshot("owner/repo", "main", "a" * 40, [], True)
    product = ProductView(key="package:example", name="Example", listing_path="product-assets/listing-assets/example.zip",
                          listing_oid="b" * 40, listing_size=100)
    content = _listing_bytes()
    with patch("catalogue_manager.services.catalogue_cache.build_products", return_value=[product]), \
         patch("catalogue_manager.services.catalogue_cache.read_blob", return_value=content) as read:
        first = process_listings(snapshot, AppConfig(environment="local"), tmp_path)
        assert read.call_count == 1
        assert len(first["processed"]) == 1
        assert first["products"][0].code == "AAK-AIG-017"
        assert thumbnail_path(tmp_path, product.key).is_file()
        second = process_listings(snapshot, AppConfig(environment="local"), tmp_path)
        assert read.call_count == 1
        assert second["products"][0].description
        stored = json.loads((tmp_path / "products.json").read_text())
        assert stored["processed_listings"][product.key] == product.listing_oid


def test_cached_catalogue_renders_thumbnail_without_archive_requests(tmp_path, monkeypatch):
    from dataclasses import asdict
    from streamlit.testing.v1 import AppTest
    snapshot = make_snapshot("owner/repo", "main", "c" * 40, [], True)
    product = ProductView(key="package:cached", name="Cached Product", customer_path="product-assets/customer-packages/cached.zip")
    (tmp_path / "products.json").write_text(json.dumps({"commit": snapshot.commit, "products": [asdict(product)], "processed_listings": {}}))
    thumb = thumbnail_path(tmp_path, product.key)
    thumb.parent.mkdir()
    Image.new("RGB", (32, 32), (86, 50, 180)).save(thumb, format="PNG")
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("CATALOGUE_STATE_DIR", str(tmp_path))
    with patch("catalogue_manager.services.inventory.load_snapshot", return_value=snapshot), \
         patch("catalogue_manager.services.product_catalogue.build_products", side_effect=AssertionError("metadata rebuilt")), \
         patch("catalogue_manager.repositories.source.read_blob", side_effect=AssertionError("archive fetched")):
        app = AppTest.from_file(Path(__file__).resolve().parents[1] / "app.py", default_timeout=10).run()
        assert not app.exception
        assert app.title[0].value == "Product Catalogue"
        assert len(app.get("image")) == 1


def test_unmatched_listing_requires_explicit_code(tmp_path):
    from dataclasses import asdict
    from catalogue_manager.services.catalogue_cache import investigate_unmatched
    row = {"type": "blob", "path": "product-assets/listing-assets/special.zip", "sha": "b" * 40, "size": 100}
    snapshot = make_snapshot("owner/repo", "main", "a" * 40, [row], True)
    product = ProductView(key="package:one", name="Product", code="AAK-GRC-001", customer_path="product-assets/customer-packages/one.zip")
    cache = {"commit": snapshot.commit, "products": [asdict(product)], "processed_listings": {}}
    (tmp_path / "products.json").write_text(json.dumps(cache))
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("listing.txt", "An unrelated product title without an explicit code.")
    with patch("catalogue_manager.services.catalogue_cache.read_blob", return_value=output.getvalue()):
        report = investigate_unmatched(snapshot, AppConfig(), tmp_path)
    assert report["results"][0]["decision"] == "unmatched_insufficient_identity_evidence"
    assert json.loads((tmp_path / "products.json").read_text())["products"][0]["listing_path"] is None
