import base64
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from catalogue_manager.config import AppConfig, load_config
from catalogue_manager.repositories.github_token import GitHubTokenSource
from catalogue_manager.repositories.source import SourceError
from catalogue_manager.security.hosted import HostedSecurityError, load_hosted_security, hosted_access_allowed
from catalogue_manager.services.deployment_bundle import load_bundle

ROOT = Path(__file__).resolve().parents[1]
TOKEN = "test-only-token"
SECRETS = {"APP_ENV": "hosted", "HOSTED_ACCESS_ENABLED": True, "GITHUB_READ_TOKEN": TOKEN,
           "ADMIN_EMAILS": ["admin@example.test"],
           "auth": {"client_id": "test-id", "client_secret": "test-client-secret", "cookie_secret": "test-cookie-secret",
                    "server_metadata_url": "https://accounts.google.com/.well-known/openid-configuration",
                    "redirect_uri": "https://example.streamlit.app/oauth2callback"}}


def test_hosted_defaults_fail_closed_and_secrets_redacted():
    assert load_config({}).environment == "hosted"
    with pytest.raises(HostedSecurityError, match="missing"):
        load_hosted_security({})
    security = load_hosted_security(SECRETS)
    assert TOKEN not in repr(security)
    assert not hosted_access_allowed(AppConfig(environment="hosted", hosted_access_enabled=True), security, None)
    assert not hosted_access_allowed(AppConfig(environment="hosted", hosted_access_enabled=True), security,
        {"is_logged_in": True, "email": "admin@example.test", "email_verified": False})
    assert not hosted_access_allowed(AppConfig(environment="hosted", hosted_access_enabled=True), security,
        {"is_logged_in": True, "email": "other@example.test", "email_verified": True})
    assert hosted_access_allowed(AppConfig(environment="hosted", hosted_access_enabled=True), security,
        {"is_logged_in": True, "email": "ADMIN@example.test", "email_verified": True})


class FakeResponse:
    def __init__(self, payload: bytes, status: int = 200, headers=None):
        self.payload = payload
        self.status_code = status
        self.headers = headers or {}
    def __enter__(self):
        return self
    def __exit__(self, *args):
        return False
    def iter_content(self, chunk_size):
        yield self.payload


def test_token_api_blob_verification_without_credential_leak():
    content = b"private-file"
    oid = hashlib.sha1(b"blob " + str(len(content)).encode() + b"\0" + content).hexdigest()
    payload = json.dumps({"encoding": "base64", "size": len(content), "sha": oid,
                          "content": base64.b64encode(content).decode()}).encode()
    source = GitHubTokenSource("owner", "repo", TOKEN)
    assert TOKEN not in repr(source)
    with patch("catalogue_manager.repositories.github_token.requests.get", return_value=FakeResponse(payload)) as get:
        assert source.read_blob(oid, len(content)) == content
        assert get.call_args.kwargs["headers"]["Authorization"] == "Bearer " + TOKEN
    with patch("catalogue_manager.repositories.github_token.requests.get", return_value=FakeResponse(b"sensitive-body", 403)):
        with pytest.raises(SourceError) as error:
            source.read_blob(oid, len(content))
        assert TOKEN not in str(error.value) and "sensitive-body" not in str(error.value)
    with pytest.raises(SourceError):
        source.read_blob(oid, None)


def test_release_bundle_is_self_contained(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    with patch("shutil.which", return_value=None), patch("catalogue_manager.repositories.source.LocalSource", side_effect=AssertionError("local source used")):
        commit, products, processed = load_bundle(ROOT / "data")
    assert len(commit) == 40
    assert len([x for x in products if not x.planned]) == 59
    assert len(processed) == 58


def test_hosted_page_works_without_local_repo_cli_or_inventory(monkeypatch):
    monkeypatch.setenv("APP_ENV", "hosted")
    user = SimpleNamespace(is_logged_in=True, get=lambda key: {"email": "admin@example.test", "email_verified": True}.get(key))
    with patch.object(st, "secrets", SimpleNamespace(to_dict=lambda: SECRETS)), \
         patch.object(st, "user", user), \
         patch("catalogue_manager.services.inventory.load_snapshot", side_effect=AssertionError("inventory used")), \
         patch("catalogue_manager.services.product_catalogue.build_products", side_effect=AssertionError("source used")), \
         patch("shutil.which", return_value=None):
        app = AppTest.from_file(ROOT / "app.py", default_timeout=10).run()
    assert not app.exception
    assert app.title[0].value == "Product Catalogue"
    assert len([button for button in app.get("button") if button.label.startswith("View Product ·")]) == 59
    assert len(app.get("image")) == 58
    assert "Showing 59 of 59 products" in [item.value for item in app.caption]


def test_hosted_denies_missing_token_and_unapproved_admin(monkeypatch):
    monkeypatch.setenv("APP_ENV", "hosted")
    missing = {**SECRETS, "GITHUB_READ_TOKEN": ""}
    with patch.object(st, "secrets", SimpleNamespace(to_dict=lambda: missing)):
        app = AppTest.from_file(ROOT / "app.py", default_timeout=10).run()
    assert not app.exception and app.error and not app.sidebar.radio
    user = SimpleNamespace(is_logged_in=True, get=lambda key: {"email": "other@example.test", "email_verified": True}.get(key))
    with patch.object(st, "secrets", SimpleNamespace(to_dict=lambda: SECRETS)), patch.object(st, "user", user):
        denied = AppTest.from_file(ROOT / "app.py", default_timeout=10).run()
    assert not denied.exception and denied.error and not denied.sidebar.radio


def test_product_navigation_callbacks_support_back_and_multiple_products(monkeypatch):
    monkeypatch.setenv("APP_ENV", "hosted")
    user = SimpleNamespace(is_logged_in=True, get=lambda key: {"email": "admin@example.test", "email_verified": True}.get(key))
    with patch.object(st, "secrets", SimpleNamespace(to_dict=lambda: SECRETS)), patch.object(st, "user", user):
        app = AppTest.from_file(ROOT / "app.py", default_timeout=10).run()
        assert not app.exception
        first = next(button for button in app.get("button") if button.label == "View Product · AAK-AIG-020")
        first.click().run()
        assert not app.exception
        assert app.session_state.page_id == "product_details"
        first_key = app.session_state.selected_product
        back = next(button for button in app.get("button") if button.label == "← Back to Catalogue")
        back.click().run()
        assert not app.exception
        assert app.session_state.page_id == "product_catalogue"
        second = next(button for button in app.get("button") if button.label == "View Product · AAK-GRC-001")
        second.click().run()
        assert not app.exception
        assert app.session_state.page_id == "product_details"
        assert app.session_state.selected_product != first_key
        assert app.session_state.selected_product.startswith("package:")
