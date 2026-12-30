from decimal import Decimal
from pathlib import Path
import pytest
from streamlit.testing.v1 import AppTest

from catalogue_manager.config import AppConfig, ConfigurationError, load_config
from catalogue_manager.models import (Licence, Namespace, PackageType, Price,
    ProductIdentity, ProductPackage, ProductRecord, Status, repository_path)
from catalogue_manager.security.access import access_allowed
from catalogue_manager.ui.navigation import PAGES


def test_config_loading_and_precedence():
    config = load_config({"APP_ENV": "local", "REQUEST_TIMEOUT_SECONDS": "20"},
                         {"REQUEST_TIMEOUT_SECONDS": 5, "SOURCE_REPOSITORY_PATH": "/tmp/catalogue"})
    assert config.request_timeout_seconds == 20
    assert config.source_repository_path == Path("/tmp/catalogue")
    assert config.cache_ttl_seconds == 300


def test_product_catalogue_helpers_import_from_repository_src():
    from catalogue_manager.services.product_catalogue import eligible_products, catalogue_category
    assert callable(eligible_products)
    assert callable(catalogue_category)


def test_missing_optional_path_and_invalid_required_settings():
    assert load_config({}).source_repository_path is None
    with pytest.raises(ConfigurationError, match="positive integer"):
        load_config({"REQUEST_TIMEOUT_SECONDS": "secret-value"})
    with pytest.raises(ConfigurationError, match="required"):
        load_config({"GITHUB_REPOSITORY_OWNER": ""})


def test_secret_value_not_exposed():
    secret = "sensitive-example-token"
    config = load_config({"SOURCE_REPOSITORY_PATH": f"/tmp/{secret}"})
    assert secret not in repr(config)
    with pytest.raises(ConfigurationError) as error:
        load_config({"REQUEST_TIMEOUT_SECONDS": secret})
    assert secret not in str(error.value)


def test_product_identity_namespace_and_validation():
    historical = ProductIdentity("h-1", Namespace.HISTORICAL, "CODE")
    volume = ProductIdentity("v-1", Namespace.VOLUME_1, "CODE")
    assert historical.source_key != volume.source_key
    with pytest.raises(ValueError):
        ProductIdentity("", Namespace.HISTORICAL, "CODE")
    with pytest.raises(ValueError):
        ProductIdentity("x", "historical", "CODE")


def test_exact_money_missing_price_and_licences():
    price = Price("NGN", "standard", Decimal("0.10") + Decimal("0.20"))
    assert price.amount == Decimal("0.30")
    assert Price("NGN", "standard").amount is None
    with pytest.raises(ValueError):
        Price("NGN", "standard", 0.3)
    record = ProductRecord(ProductIdentity("x", Namespace.VOLUME_1, "C"),
        licences=(Licence("standard", sku="SKU-1"), Licence("extended", sku="SKU-2")),
        prices=(price,))
    assert [x.sku for x in record.licences] == ["SKU-1", "SKU-2"]
    with pytest.raises(ValueError):
        ProductRecord(record.identity, licences=(Licence("same"), Licence("same")))


def test_private_package_reference_validation():
    package = ProductPackage("p", "x", PackageType.CUSTOMER, None, "packages/item.zip", "item.zip")
    assert package.sha256 is None
    for path in ("../item.zip", "/tmp/item.zip", "a/../item.zip", "C:/item.zip"):
        with pytest.raises(ValueError):
            repository_path(path)
    with pytest.raises(ValueError):
        ProductPackage("p", "x", PackageType.CUSTOMER, None, "packages/item.zip", "wrong.zip")


def test_hosted_denied_even_when_enabled():
    assert access_allowed(AppConfig(environment="local"))
    assert not access_allowed(AppConfig(environment="hosted", hosted_access_enabled=True))


def test_app_startup_and_navigation(monkeypatch, tmp_path):
    from unittest.mock import patch
    from catalogue_manager.services.inventory import make_snapshot
    from catalogue_manager.services.product_catalogue import ProductView
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("CATALOGUE_STATE_DIR", str(tmp_path))
    snapshot = make_snapshot("owner/repo", "main", "a" * 40, [], True)
    product = ProductView(key="package:fixture", name="Fixture Product", customer_path="product-assets/customer-packages/fixture.zip")
    with patch("catalogue_manager.services.inventory.load_snapshot", return_value=snapshot), patch("catalogue_manager.services.product_catalogue.build_products", return_value=[product]):
        app = AppTest.from_file(Path(__file__).resolve().parents[1] / "app.py", default_timeout=10).run()
        assert not app.exception
        assert len(app.sidebar.radio[0].options) == 2
        assert app.title[0].value == "Product Catalogue"
        app.session_state["selected_product"] = product.key
        app.sidebar.radio[0].set_value("product_details").run()
        assert not app.exception
        assert app.title[0].value == "Product Details"


def test_app_hosted_gate(monkeypatch):
    monkeypatch.setenv("APP_ENV", "hosted")
    app = AppTest.from_file(Path(__file__).resolve().parents[1] / "app.py").run()
    assert not app.exception
    assert any("Hosted access is disabled" in item.value for item in app.error)
    assert not app.sidebar.radio
