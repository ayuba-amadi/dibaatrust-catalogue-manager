import json
import subprocess
from pathlib import Path
from unittest.mock import patch
import pytest
from streamlit.testing.v1 import AppTest
from catalogue_manager.config import AppConfig
from catalogue_manager.repositories.source import GitHubSource, LocalSource, SourceError, _run
from catalogue_manager.services.inventory import Classification, classify, filter_files, load_snapshot, make_snapshot, save_snapshot
from catalogue_manager.services.refresh import refresh

COMMIT = "a" * 40


def test_local_discovery_commit_and_sparse_availability(tmp_path):
    repo = tmp_path / "source"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.test"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
    (repo / "catalog.json").write_text('{"products": []}')
    subprocess.run(["git", "-C", str(repo), "add", "catalog.json"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "fixture"], check=True)
    source = LocalSource(repo)
    commit = source.commit()
    assert len(commit) == 40
    assert source.tree(commit)[0]["path"] == "catalog.json"
    (repo / "catalog.json").unlink()
    assert not source.available("catalog.json")
    assert source.metadata(commit, "catalog.json") == b'{"products": []}'
    with pytest.raises(SourceError):
        LocalSource(tmp_path / "missing")


def test_path_classification_and_counts():
    rows = [{"type": "blob", "path": path, "sha": "b" * 40, "size": size} for path, size in (
        ("product-assets/customer-packages/AAK-GRC-001_CUSTOMER_PACKAGE.zip", 10),
        ("products/AAK-GRC-001/listing/AAK-GRC-001_SHOPIFY_LISTING_PACKAGE.zip", 20),
        ("products/AAK-GRC-001/validated/media/hero.png", 30),
        ("product-data/catalog/catalog.json", None),
        ("product-production/volume-1/product-workspaces/AAK-GRC-0001/readme.md", 2),
        ("product-production/volume-1/product-workspaces/AAK-GRC-0002/readme.md", 2),
        ("product-assets/mystery.bin", None),
    )]
    snapshot = make_snapshot("owner/repo", "main", COMMIT, rows, True, lambda p: False)
    assert snapshot.metrics["customer_packages"] == 1
    assert snapshot.metrics["listing_packages"] == 1
    assert snapshot.metrics["product_images"] == 1
    assert snapshot.metrics["production_workspaces"] == 2
    assert snapshot.metrics["manual_review"] == 1
    assert snapshot.files[3].size_bytes is None
    assert snapshot.files[0].availability == "sparse_unavailable"
    assert snapshot.files[0].git_oid != snapshot.files[0].__dict__.get("sha256")
    assert filter_files(snapshot.files, "hero", "PRODUCT_IMAGE")[0].filename == "hero.png"
    assert classify("product-data/products/AAK-GRC-001.json")[2] == "historical"
    assert classify("product-production/volume-1/product-workspaces/AAK-GRC-0001/notes.md")[2] == "volume_1"
    assert classify("product-assets/mystery.zip")[0] == Classification.UNCLASSIFIED
    assert classify("product-assets/listing-assets/AAK_CGFT_Shopify_Listing_Assets_v1.0.zip")[0] == Classification.LISTING_PACKAGE


def test_duplicate_invalid_and_partial_snapshot():
    row = {"type": "blob", "path": "product-data/catalog/catalog.json", "sha": "b", "size": 4}
    snapshot = make_snapshot("owner/repo", "main", COMMIT, [row, row, {"type": "blob", "path": "../bad"}], True)
    assert not snapshot.complete
    assert snapshot.metrics["repository_files"] == 1
    assert snapshot.errors


def test_snapshot_serialization(tmp_path):
    snapshot = make_snapshot("owner/repo", "main", COMMIT, [], False, errors=("Truncated tree",))
    save_snapshot(snapshot, tmp_path)
    assert load_snapshot(tmp_path) == snapshot
    assert load_snapshot(tmp_path / "missing") is None


def test_github_tree_truncation_fallback():
    source = GitHubSource("owner", "repo")
    responses = iter([
        {"tree": [{"path": "partial", "type": "blob"}], "truncated": True},
        {"tree": [{"path": "dir", "type": "tree", "sha": "d"}], "truncated": False},
        {"tree": [{"path": "file.json", "type": "blob", "size": 5, "sha": "f"}], "truncated": False},
    ])
    source.api = lambda endpoint: next(responses)
    rows, complete = source.tree(COMMIT)
    assert complete and rows[0]["path"] == "dir/file.json"


def test_github_truncated_unresolved():
    source = GitHubSource("owner", "repo")
    responses = iter([{"tree": [], "truncated": True}, {"tree": [], "truncated": True}])
    source.api = lambda endpoint: next(responses)
    assert source.tree(COMMIT) == ([], False)


def test_github_errors_sanitized_and_rate_limit():
    with patch("catalogue_manager.repositories.source.subprocess.run") as run:
        run.return_value = subprocess.CompletedProcess([], 1, "", "rate limit: secret-token")
        with pytest.raises(SourceError, match="rate limit") as error:
            _run(["gh", "api", "irrelevant"], 1)
        assert "secret-token" not in str(error.value)
        run.return_value = subprocess.CompletedProcess([], 1, "", "authentication failed: secret-token")
        with pytest.raises(SourceError, match="authentication") as error:
            _run(["gh", "api", "irrelevant"], 1)
        assert "secret-token" not in str(error.value)
    with patch("catalogue_manager.repositories.source.shutil.which", return_value="/usr/bin/gh"), patch("catalogue_manager.repositories.source._run", return_value="invalid"):
        with pytest.raises(SourceError, match="invalid JSON"):
            GitHubSource("owner", "repo").api("x")


def test_refresh_manifest_counts_from_mocked_local_source(tmp_path):
    with patch("catalogue_manager.services.refresh.LocalSource") as factory:
        source = factory.return_value
        source.branch.return_value = "main"
        source.commit.return_value = COMMIT
        source.tree.return_value = [
            {"path": "product-data/catalog/catalog.json", "type": "blob", "sha": "a", "size": 5},
            {"path": "product-production/volume-1/manifests/volume1-products.json", "type": "blob", "sha": "b", "size": 5},
        ]
        source.metadata.side_effect = [b'{"products":[{},{}]}', b'[{}]']
        source.available.return_value = True
        config = AppConfig(environment="local", source_repository_path=tmp_path)
        snapshot = refresh(config, tmp_path / "state")
        assert snapshot.complete
        assert snapshot.metrics["historical_catalogue_records"] == 2
        assert snapshot.metrics["volume_1_catalogue_records"] == 1
        assert snapshot.metrics["verified_completed_products"] is None


def test_streamlit_inventory_rendering(tmp_path, monkeypatch):
    from catalogue_manager.services.product_catalogue import ProductView
    snapshot = make_snapshot("owner/repo", "main", COMMIT,
        [{"path": "product-assets/customer-packages/AAK-GRC-001_CUSTOMER_PACKAGE.zip", "type": "blob", "sha": "b", "size": 9}], True)
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("CATALOGUE_STATE_DIR", str(tmp_path))
    product = ProductView(key="package:test", name="Test Product", customer_path="product-assets/customer-packages/AAK-GRC-001_CUSTOMER_PACKAGE.zip")
    with patch("catalogue_manager.services.inventory.load_snapshot", return_value=snapshot), patch("catalogue_manager.services.product_catalogue.build_products", return_value=[product]):
        app = AppTest.from_file(Path(__file__).resolve().parents[1] / "app.py", default_timeout=10).run()
        assert not app.exception
        assert app.title[0].value == "Product Catalogue"
        assert any("1 products available for registration" in item.value for item in app.caption)
        assert any("Showing 1 of 1 products" in item.value for item in app.caption)
