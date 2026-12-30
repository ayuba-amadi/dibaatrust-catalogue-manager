import io
import json
import zipfile
from pathlib import Path
from unittest.mock import patch
import pytest
from catalogue_manager.config import AppConfig
from catalogue_manager.repositories.source import SourceError, read_blob
from catalogue_manager.services.inventory import make_snapshot
from catalogue_manager.services.product_catalogue import (ProductView, build_products, enrich_from_listing,
    inspect_zip, read_archive_member, _safe_price, eligible_products, catalogue_category)

COMMIT = "a" * 40


def test_eligible_catalogue_excludes_planned_and_uncategorised_is_stable():
    products = [
        ProductView(key="existing", name="Existing", category="AI Governance",
                    customer_path="packages/existing.zip"),
        ProductView(key="planned", name="Planned", planned=True,
                    customer_path="packages/planned.zip"),
        ProductView(key="missing", name="Missing package", category="Ignored"),
        ProductView(key="uncategorised", name="Uncategorised", customer_path="packages/u.zip"),
    ]
    eligible = eligible_products(products)
    assert [product.key for product in eligible] == ["existing", "uncategorised"]
    assert catalogue_category(eligible[-1]) == "Uncategorized"


def fixture_zip(files):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return output.getvalue()


def test_primary_packages_pair_by_exact_stem_and_planned_separate(tmp_path):
    paths = ["product-assets/customer-packages/AAK_Example_v1.0_CUSTOMER_PACKAGE.zip",
             "product-assets/listing-assets/AAK_Example_v1.0_SHOPIFY_LISTING_PACKAGE.zip",
             "product-assets/listing-assets/AAK_Different_v1.0_SHOPIFY_LISTING_PACKAGE.zip",
             "package-audit/AAK_Example_v1.0_CUSTOMER_PACKAGE.zip",
             "product-production/volume-1/manifests/volume1-products.json"]
    snapshot = make_snapshot("owner/repo", "main", COMMIT,
        [{"type": "blob", "path": p, "sha": "b" * 40, "size": 10} for p in paths], True)
    volume = [{"product_code": "AAK-GRC-0001", "title": "Planned", "customer_package_expected_path": "missing.zip"}]
    with patch("catalogue_manager.services.product_catalogue._read_metadata", side_effect=lambda c, commit, path: volume if path.endswith("volume1-products.json") else None):
        products = build_products(snapshot, AppConfig(source_repository_path=tmp_path))
    assert len(products) == 2
    assert products[0].customer_path and products[0].listing_path
    assert products[0].code is None
    assert products[1].planned and products[1].code == "AAK-GRC-0001"


def test_listing_enrichment_description_prices_images_and_identity_conflict():
    product = ProductView(key="x", name="From package", code="AAK-GRC-002", listing_path="product-assets/listing-assets/x.zip", listing_oid="a" * 40)
    listing = {"product": {"code": "AAK-GRC-002", "title": "Actual Product | AAK-GRC-002", "body_markdown": "# Preserved\n\nDescription", "handle": "actual"},
               "variants": [{"title": "Professional", "sku": "AAK-GRC-002-PRO", "currency": "GBP", "price": "395.00"}],
               "seo": {"title": "SEO title"}, "collections": ["All Digital Products", "Cybersecurity"]}
    content = fixture_zip({"safe/AAK-GRC-002_SHOPIFY_LISTING.json": json.dumps(listing), "safe/hero.png": b"image"})
    result = enrich_from_listing(product, content)
    assert result.description == "# Preserved\n\nDescription"
    assert result.variants[0]["price"] == "395.00"
    assert result.images[0]["filename"] == "hero.png"
    assert result.category == "Cybersecurity"
    assert read_archive_member(content, "safe/hero.png") == b"image"
    conflict = ProductView(key="x", name="X", code="AAK-GRC-003", listing_path=product.listing_path)
    assert enrich_from_listing(conflict, content).conflicts


def test_archive_safety_and_missing_values():
    with pytest.raises(SourceError):
        inspect_zip(fixture_zip({"../escape.txt": "bad"}))
    with pytest.raises(SourceError):
        inspect_zip(fixture_zip({"safe.txt": "x" * 100}), max_expanded=5)
    assert _safe_price(None) is None
    assert _safe_price("NaN") is None
    assert _safe_price("0.30") == "0.30"


def test_blob_access_fail_closed():
    with pytest.raises(SourceError, match="Hosted"):
        read_blob(AppConfig(environment="hosted"), "a" * 40, 1)
    with pytest.raises(SourceError, match="size"):
        read_blob(AppConfig(environment="local"), "a" * 40, None)


def test_listing_copy_schema_and_explicit_prices():
    product = ProductView(key="x", name="Package label", listing_path="product-assets/listing-assets/x.zip")
    content = fixture_zip({
        "safe/listing-copy.md": "# Real title\n\nProduct code: AAK-AIG-017\n\nOriginal description.",
        "safe/product-data.json": json.dumps({"handle": "real-title", "collections": ["All Digital Products", "AI Governance"]}),
        "safe/licence-options.md": "# Licence Options\nProfessional £329 AAK-AIG-017-PRO. Single Organisation £579 AAK-AIG-017-ORG.",
        "safe/seo.json": json.dumps({"title": "SEO", "meta_description": "Summary"}),
    })
    result = enrich_from_listing(product, content)
    assert result.code == "AAK-AIG-017"
    assert result.description.endswith("Original description.")
    assert result.category == "AI Governance"
    assert [v["price"] for v in result.variants] == ["329", "579"]
    assert result.seo_title == "SEO"


def test_admin_download_preparation_uses_selected_blob_only(monkeypatch, tmp_path):
    from streamlit.testing.v1 import AppTest
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("CATALOGUE_STATE_DIR", str(tmp_path))
    snapshot = make_snapshot("owner/repo", "main", "c" * 40, [], True)
    product = ProductView(key="package:only", name="Only Product", customer_path="product-assets/customer-packages/only.zip",
                          customer_oid="b" * 40, customer_size=4)
    with patch("catalogue_manager.services.inventory.load_snapshot", return_value=snapshot), \
         patch("catalogue_manager.services.product_catalogue.build_products", return_value=[product]), \
         patch("catalogue_manager.repositories.source.read_blob", return_value=b"PK\\x03\\x04"):
        app = AppTest.from_file(Path(__file__).resolve().parents[1] / "app.py", default_timeout=10).run()
        app.session_state["selected_product"] = product.key
        app.sidebar.radio[0].set_value("product_details").run()
        assert not app.exception
        for button in app.button:
            if "Prepare administrator" in button.label:
                button.click().run()
                break
        assert not app.exception
        assert app.session_state["customer_download"][0] == product.key


def test_markdown_listing_with_bold_code_and_dash_prices():
    product = ProductView(key="x", name="Source package", listing_path="product-assets/listing-assets/x.zip")
    content = fixture_zip({"safe/listing-copy.md": "# Example\n\n**Product code:** AAK-IRC-027  \n**Version:** 1.0\n\n## Designed for\nTeams.\n\nProfessional - £319 - AAK-IRC-027-PRO. Single Organisation - £559 - AAK-IRC-027-ORG."})
    result = enrich_from_listing(product, content)
    assert result.code == "AAK-IRC-027"
    assert result.version == "1.0"
    assert len(result.variants) == 2
    assert "Teams." in result.audience


def test_flat_listing_json_and_explicit_gbp_variants():
    product = ProductView(key="x", name="From package", listing_path="product-assets/listing-assets/x.zip")
    content = fixture_zip({
        "safe/AAK-ISM-008_SHOPIFY_LISTING.json": json.dumps({"product_code": "AAK-ISM-008", "title": "Access Control Governance Toolkit", "collection": "Information Security Management", "positioning": "Source positioning paragraph.", "package_contents": ["Policy", "Workbook"], "licences": [{"title": "Professional", "sku": "AAK-ISM-008-PRO", "price_gbp": 319}]}),
        "safe/AAK-ISM-008_SHOPIFY_LISTING.md": "# Access Control Governance Toolkit\n\nFull source description.",
        "safe/AAK-ISM-008_VARIANTS_AND_PRICING.json": json.dumps({"variants": [{"title": "Professional", "sku": "AAK-ISM-008-PRO", "price_gbp": 319}]})
    })
    result = enrich_from_listing(product, content)
    assert result.code == "AAK-ISM-008"
    assert result.category == "Information Security Management"
    assert result.description.endswith("Full source description.")
    assert result.contents == ["Policy", "Workbook"]
    assert len(result.variants) == 1
    assert result.variants[0]["currency"] == "GBP"


def test_listing_copy_json_and_price_without_inline_sku():
    product = ProductView(key="x", name="Package", listing_path="product-assets/listing-assets/x.zip")
    content = fixture_zip({
        "safe/AAK-PRV-013_SHOPIFY_LISTING_COPY.json": json.dumps({"product_code": "AAK-PRV-013", "title": "Data Mapping", "listing": "Complete source listing description."}),
        "safe/AAK-PRV-013_VARIANTS_AND_PRICING.json": json.dumps({"variants": [{"licence": "Professional", "sku": "AAK-PRV-013-PRO", "price_gbp": 259}]}),
        "safe/listing-copy.md": "# Data Mapping\n\nProfessional £259; full source terms."
    })
    result = enrich_from_listing(product, content)
    assert result.code == "AAK-PRV-013"
    assert result.description
    assert any(v["currency"] == "GBP" and v["price"] == "259" and v["sku"] == "AAK-PRV-013-PRO" for v in result.variants)


def test_equal_numeric_prices_do_not_duplicate_variants():
    from catalogue_manager.services.product_catalogue import normalise_variants
    variants = [{"name": "Professional", "sku": "AAK-GRC-002-PRO", "currency": None, "price": "395.00"},
                {"name": "Professional", "sku": "AAK-GRC-002-PRO", "currency": "GBP", "price": "395"},
                {"name": "Professional", "sku": "AAK-GRC-002-PRO", "currency": "GBP", "price": "395.00"}]
    assert len(normalise_variants(variants)) == 1
    assert normalise_variants(variants)[0]["currency"] == "GBP"
