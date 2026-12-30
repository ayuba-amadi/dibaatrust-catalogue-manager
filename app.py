"""Dibaa Trust internal product catalogue viewer."""
import json
import io
import os
import sys
import zipfile
from dataclasses import asdict, replace
from pathlib import Path
from math import ceil
from urllib.parse import quote
sys.path.insert(0, str(Path(__file__).parent / "src"))

import streamlit as st
from catalogue_manager.config import ConfigurationError, load_config
from catalogue_manager.repositories.source import SourceError, read_blob
from catalogue_manager.repositories.github_token import GitHubTokenSource
from catalogue_manager.security.hosted import HostedSecurityError, load_hosted_security, hosted_access_allowed
from catalogue_manager.services.deployment_bundle import load_bundle
from catalogue_manager.security.access import access_allowed
from catalogue_manager.services.inventory import load_snapshot
from catalogue_manager.services.product_catalogue import (ProductView, build_products, enrich_from_listing,
    read_archive_member)
from catalogue_manager.services.catalogue_cache import thumbnail_path, _write_thumbnail
from catalogue_manager.ui.navigation import PAGES, PAGE_LABELS

st.set_page_config(page_title="Dibaa Trust Product Catalogue", layout="wide", initial_sidebar_state="expanded")
try:
    try:
        app_secrets = st.secrets.to_dict()
    except (FileNotFoundError, st.errors.StreamlitSecretNotFoundError):
        app_secrets = {}
    config = load_config(secrets=app_secrets)
except ConfigurationError as exc:
    st.error(f"Configuration error: {exc}")
    st.stop()
hosted_source = None
if config.environment == "hosted":
    if not config.hosted_access_enabled:
        st.error("Hosted access is disabled.")
        st.stop()
    try:
        hosted_security = load_hosted_security(app_secrets)
    except HostedSecurityError as exc:
        st.error(str(exc))
        st.stop()
    if not st.user.is_logged_in:
        st.title("Administrator sign in")
        if st.button("Sign in"):
            st.login()
        st.stop()
    user_claims = {"is_logged_in": bool(st.user.is_logged_in),
                   "email": st.user.get("email"),
                   "email_verified": st.user.get("email_verified")}
    if not hosted_access_allowed(config, hosted_security, user_claims):
        st.error("Administrator access denied.")
        st.stop()
    hosted_source = GitHubTokenSource(config.github_repository_owner, config.github_repository_name,
        hosted_security.github_token, config.request_timeout_seconds, config.max_asset_download_bytes)
else:
    if config.source_repository_path is None:
        sibling_source = Path(__file__).resolve().parent.parent / "aa-kuraye-shopify-light"
        if (sibling_source / ".git").exists():
            config = replace(config, source_repository_path=sibling_source)
    if not access_allowed(config):
        st.error("Application access is disabled.")
        st.stop()

state_dir = Path(os.environ.get("CATALOGUE_STATE_DIR", str(Path(__file__).parent / ".local")))
bundle_dir = Path(__file__).parent / "data"
if config.environment == "hosted":
    try:
        source_commit, products, processed_listings = load_bundle(bundle_dir)
    except SourceError as exc:
        st.error(str(exc))
        st.stop()
    thumbnail_dir = bundle_dir
    inventory_complete = True
else:
    try:
        snapshot = load_snapshot(state_dir)
    except SourceError as exc:
        st.error(str(exc))
        st.stop()
    if snapshot is None:
        st.error("Product inventory is unavailable. Run the local inventory refresh script first.")
        st.stop()

    @st.cache_data(show_spinner=False)
    def product_index(commit: str, snapshot_id: str, cache_mtime: int):
        cache = state_dir / "products.json"
        if cache.exists():
            try:
                data = json.loads(cache.read_text(encoding="utf-8"))
                if data.get("commit") == commit:
                    return [ProductView(**row) for row in data["products"]]
            except (OSError, ValueError, TypeError, KeyError):
                pass
        products = build_products(snapshot, config)
        cache.write_text(json.dumps({"commit": commit, "products": [asdict(p) for p in products]}, ensure_ascii=False), encoding="utf-8")
        cache.chmod(0o600)
        return products

    product_cache_path = state_dir / "products.json"
    products = product_index(snapshot.commit, snapshot.snapshot_id, product_cache_path.stat().st_mtime_ns if product_cache_path.exists() else 0)
    try:
        cached_metadata = json.loads(product_cache_path.read_text(encoding="utf-8")) if product_cache_path.exists() else {}
    except (OSError, ValueError):
        cached_metadata = {}
    processed_listings = cached_metadata.get("processed_listings", {}) if cached_metadata.get("commit") == snapshot.commit else {}
    thumbnail_dir = state_dir
    source_commit = snapshot.commit
    inventory_complete = snapshot.complete

def asset_bytes(oid: str, size: int | None) -> bytes:
    return hosted_source.read_blob(oid, size) if hosted_source else read_blob(config, oid, size)

def eligible_catalogue_products(records):
    """Keep startup independent of optional helper attributes in a stale hosted module."""
    return [product for product in records if not product.planned and bool(product.customer_path)]

def catalogue_category_label(product):
    value = product.category.strip() if isinstance(product.category, str) else ""
    return value or "Uncategorized"

catalogue_products = eligible_catalogue_products(products)
by_key = {p.key: p for p in catalogue_products}

def available(value):
    return value if value not in (None, "", []) else "Not Available"

def price_for(product, currency):
    prices = [v for v in product.variants if v.get("currency") == currency and v.get("price") is not None]
    return f"{currency} {prices[0]['price']} ({prices[0].get('name') or 'variant'}; Not Verified)" if prices else "Not Available"

LICENCES = ("Professional", "Single Organisation", "Consultant")

def licence_variant(product, licence):
    matches = [v for v in product.variants if (v.get("name") or "").strip().casefold() == licence.casefold()]
    return matches[0] if matches else None

def registration_values(product, licence):
    variant = licence_variant(product, licence)
    base_slug = product.slug or "" if product.slug else ""
    licence_slug = {"Professional": "professional", "Single Organisation": "single-organisation", "Consultant": "consultant"}[licence]
    name = (variant or {}).get("registration_name") or (variant or {}).get("name")
    slug = (variant or {}).get("registration_slug")
    return {
        "name": name or f"{product.name} — {licence}",
        "slug": slug or f"{base_slug or product.key.removeprefix('package:')}-{licence_slug}",
        "sku": (variant or {}).get("sku"),
        "variant": variant,
    }

def price_value(variant, currency):
    if not variant or variant.get("currency") != currency or variant.get("price") in (None, ""):
        return ""
    return str(variant["price"])

def copy_field(label, value, key):
    st.caption(label)
    st.code(value or "", language=None)

def customer_github_url(path):
    return "https://github.com/ayuba-amadi/aa-kuraye-shopify/blob/" + source_commit + "/" + quote(path, safe="/")

def customer_description(product):
    text = (product.description or product.short_description or "").strip()
    lines = text.splitlines()
    while lines and (not lines[0].strip() or lines[0].lstrip().startswith("#") or lines[0].lower().startswith(("product code:", "version:"))):
        lines.pop(0)
    cleaned = "\n".join(lines).strip()
    if product.name and cleaned.startswith(product.name):
        cleaned = cleaned[len(product.name):].lstrip(" \n:#")
    return cleaned

def open_product(key):
    st.session_state.selected_product = key
    st.session_state.page_id = "product_details"
    st.session_state.nav_widget = "product_details"

def return_to_catalogue():
    st.session_state.page_id = "product_catalogue"
    st.session_state.nav_widget = "product_catalogue"

def sync_navigation():
    st.session_state.page_id = st.session_state.nav_widget

def prepare_customer_download(product):
    try:
        st.session_state.customer_download = (product.key, asset_bytes(product.customer_oid, product.customer_size))
        st.session_state.customer_download_error = None
    except SourceError as exc:
        st.session_state.customer_download_error = str(exc)

st.markdown("""<style>
h1, h2, h3 { color: #39217D; }
a:focus-visible, button:focus-visible, input:focus-visible { outline: 3px solid #5632B4; outline-offset: 2px; }
</style>""", unsafe_allow_html=True)
st.sidebar.title("Dibaa Trust")
st.sidebar.caption("Product Catalogue")
if config.environment == "hosted" and st.sidebar.button("Sign out"):
    st.logout()
if st.session_state.get("page_id") not in PAGE_LABELS:
    st.session_state.page_id = "product_catalogue"
if st.session_state.get("nav_widget") not in PAGE_LABELS:
    st.session_state.nav_widget = st.session_state.page_id
page = st.sidebar.radio("Navigation", [key for key, _ in PAGES], format_func=PAGE_LABELS.__getitem__,
    key="nav_widget", on_change=sync_navigation)
page = st.session_state.page_id
st.title(PAGE_LABELS[page])

if page == "product_catalogue":
    st.caption(f"{len(catalogue_products)} products available for registration")
    if not inventory_complete:
        st.warning("The inventory snapshot is partial; catalogue counts may be incomplete.")
    controls = st.columns(2)
    with controls[0]: search = st.text_input("Search name, code, SKU or category", key="catalogue_search")
    category_counts = {}
    for product in catalogue_products:
        label = catalogue_category_label(product)
        category_counts[label] = category_counts.get(label, 0) + 1
    category_options = [f"All categories ({len(catalogue_products)})"] + [
        f"{label} ({category_counts[label]})" for label in sorted(category_counts)
    ]
    with controls[1]: category_option = st.selectbox("Category", category_options, key="catalogue_category")
    category = category_option.rsplit(" (", 1)[0]
    filtered = []
    for product in catalogue_products:
        haystack = " ".join([product.name, product.code or "", catalogue_category_label(product)] + [v.get("sku") or "" for v in product.variants]).casefold()
        if search.casefold().strip() not in haystack:
            continue
        if not category_option.startswith("All categories") and catalogue_category_label(product) != category:
            continue
        filtered.append(product)
    st.caption(f"Showing {len(filtered)} of {len(catalogue_products)} products")
    if not filtered:
        st.info("No products match these filters.")
        if st.button("Reset filters", key="reset_catalogue_filters"):
            st.session_state.catalogue_search = ""
            st.session_state.catalogue_category = category_options[0]
            st.rerun()
    for start in range(0, len(filtered), 3):
        cols = st.columns(3)
        for col, p in zip(cols, filtered[start:start + 3]):
            with col:
                thumb = thumbnail_path(thumbnail_dir, p.key)
                if thumb.is_file(): st.image(str(thumb), width=160)
                else: st.caption("Thumbnail unavailable")
                st.subheader(p.name)
                st.caption(f"{available(p.code)} · {catalogue_category_label(p)}")
                st.button(f"View Product · {available(p.code)}", key="grid_" + p.key, on_click=open_product, args=(p.key,))
else:
    st.button("← Back to Catalogue", key="back_to_catalogue", on_click=return_to_catalogue)
    key = st.session_state.get("selected_product")
    if key not in by_key:
        st.info("Select a product from Product Catalogue.")
        st.stop()
    product = by_key[key]
    listing_bytes = None
    if product.listing_oid and product.listing_size is not None:
        try:
            @st.cache_data(show_spinner=False)
            def cached_blob(oid, size):
                return asset_bytes(oid, size)
            listing_bytes = cached_blob(product.listing_oid, product.listing_size)
            if config.environment == "local" and processed_listings.get(key) != product.listing_oid:
                product = enrich_from_listing(product, listing_bytes)
                _write_thumbnail(state_dir, product, listing_bytes, config)
                processed_listings[key] = product.listing_oid
            if asdict(product) != asdict(by_key[key]):
                updated = [product if item.key == key else item for item in products]
                product_cache = state_dir / "products.json"
                product_cache.write_text(json.dumps({"commit": source_commit, "products": [asdict(item) for item in updated], "processed_listings": processed_listings, "processing_errors": cached_metadata.get("processing_errors", {})}, ensure_ascii=False), encoding="utf-8")
                product_cache.chmod(0o600)
                product_index.clear()
        except SourceError as exc:
            st.warning(f"Listing package details unavailable: {exc}")
    for conflict in product.conflicts: st.warning(conflict)
    st.subheader(product.name)
    st.caption(f"{available(product.code)} · {available(product.category)}")
    licence = st.radio("Licence", LICENCES, horizontal=True, key=f"licence_{product.key}")
    values = registration_values(product, licence)
    if not values["variant"]: st.info("This licence has no source SKU or price for this product.")
    st.markdown("### Registration fields")
    left, right = st.columns(2)
    with left: copy_field("Name", values["name"], f"name_{product.key}")
    with right: copy_field("Slug", values["slug"], f"slug_{product.key}")
    left, right = st.columns(2)
    with left: copy_field("SKU", values["sku"], f"sku_{product.key}")
    with right: st.text_input("Status", value="Draft", key=f"status_{product.key}")
    description = customer_description(product)
    copy_field("Description", description, f"description_{product.key}")
    prices = st.columns(2)
    for column, currency in zip(prices, ("NGN", "GBP")):
        with column: copy_field(f"{currency} price", price_value(values["variant"], currency), f"{currency}_{product.key}")
    prices = st.columns(2)
    for column, currency in zip(prices, ("EUR", "USD")):
        with column: copy_field(f"{currency} price", price_value(values["variant"], currency), f"{currency}_{product.key}")
    st.caption("Source prices require commercial verification.")
    github_url = customer_github_url(product.customer_path) if product.customer_path else ""
    copy_field("Product package link", github_url, f"package_url_{product.key}")
    if github_url: st.link_button("Open GitHub", github_url)
    package_bytes = None
    if product.customer_path:
        try: package_bytes = asset_bytes(product.customer_oid, product.customer_size)
        except SourceError as exc: st.warning(f"ZIP download unavailable: {exc}")
    if package_bytes is not None:
        # Keep the already-fetched bytes scoped to the selected product for the direct download.
        st.session_state.customer_download = (product.key, package_bytes)
        st.download_button("Download ZIP", package_bytes, file_name=Path(product.customer_path).name, mime="application/zip", key=f"zip_{product.key}")
    st.markdown("### Product images")
    image_blobs = []
    if product.images:
        for start in range(0, len(product.images), 4):
            cols = st.columns(4)
            for column, image in zip(cols, product.images[start:start + 4]):
                try:
                    blob = read_archive_member(listing_bytes, image["member"]) if image["member"] and listing_bytes else asset_bytes(image["oid"], image["size"])
                    image_blobs.append((image["filename"], blob))
                    with column:
                        st.image(blob, caption=image["filename"], use_container_width=True)
                        with st.expander("Full size"): st.image(blob, use_container_width=True)
                        st.download_button("Download Image", blob, file_name=image["filename"], key=f"image_{product.key}_{image['filename']}")
                except SourceError: st.caption("Image unavailable")
        if image_blobs:
            archive = io.BytesIO()
            with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as output:
                for filename, blob in image_blobs: output.writestr(filename, blob)
            st.download_button("Download All Images", archive.getvalue(), file_name=f"{product.key.replace(':', '_')}_images.zip", mime="application/zip")
    else: st.caption("No original product images available.")
