"""Dibaa Trust internal product catalogue viewer."""
import json
import os
import sys
from dataclasses import asdict, replace
from pathlib import Path
from math import ceil
sys.path.insert(0, str(Path(__file__).parent / "src"))

import streamlit as st
from catalogue_manager.config import ConfigurationError, load_config
from catalogue_manager.repositories.source import SourceError, read_blob
from catalogue_manager.repositories.github_token import GitHubTokenSource
from catalogue_manager.security.hosted import HostedSecurityError, load_hosted_security, hosted_access_allowed
from catalogue_manager.services.deployment_bundle import load_bundle
from catalogue_manager.security.access import access_allowed
from catalogue_manager.services.inventory import load_snapshot
from catalogue_manager.services.product_catalogue import ProductView, build_products, enrich_from_listing, read_archive_member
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

by_key = {p.key: p for p in products}

def available(value):
    return value if value not in (None, "", []) else "Not Available"

def price_for(product, currency):
    prices = [v for v in product.variants if v.get("currency") == currency and v.get("price") is not None]
    return f"{currency} {prices[0]['price']} ({prices[0].get('name') or 'variant'}; Not Verified)" if prices else "Not Available"

def open_product(key):
    st.session_state.selected_product = key
    st.session_state.page_id = "product_details"
    st.session_state.nav_widget = "product_details"

def return_to_catalogue():
    st.session_state.page_id = "product_catalogue"
    st.session_state.nav_widget = "product_catalogue"

def sync_navigation():
    st.session_state.page_id = st.session_state.nav_widget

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
    packaged = [p for p in products if not p.planned]
    st.caption(f"{len(packaged)} products represented by primary customer packages · source commit {source_commit[:12]}")
    if not inventory_complete:
        st.warning("The inventory snapshot is partial; catalogue counts may be incomplete.")
    search = st.text_input("Search name, code or SKU")
    categories = sorted({p.category for p in products if p.category})
    category = st.selectbox("Category", ["All"] + categories)
    package_filter = st.selectbox("Package availability", ["All", "Both packages", "Customer only", "Listing only"])
    currency = st.selectbox("Currency", ["GBP", "NGN", "EUR", "USD"])
    include_planned = st.checkbox("Show planned Volume 1 entries", value=False)
    view = st.radio("View", ["Grid", "Table"], horizontal=True)
    filtered = []
    for product in products:
        if product.planned and not include_planned:
            continue
        haystack = " ".join([product.name, product.code or ""] + [v.get("sku") or "" for v in product.variants]).casefold()
        if search.casefold().strip() not in haystack:
            continue
        if category != "All" and product.category != category:
            continue
        if package_filter == "Both packages" and not (product.customer_path and product.listing_path):
            continue
        if package_filter == "Customer only" and not (product.customer_path and not product.listing_path):
            continue
        if package_filter == "Listing only" and not (product.listing_path and not product.customer_path):
            continue
        filtered.append(product)
    st.caption(f"{len(filtered)} matching products")
    per_page = 12
    pages = max(1, ceil(len(filtered) / per_page))
    page_number = st.number_input("Page", min_value=1, max_value=pages, value=1, step=1)
    visible = filtered[(page_number - 1) * per_page:page_number * per_page]
    if view == "Table":
        st.dataframe([{"Name": p.name, "Code": available(p.code), "Category": available(p.category),
            "Price": price_for(p, currency), "Customer ZIP": "Yes" if p.customer_path else "No",
            "Listing ZIP": "Yes" if p.listing_path else "No", "Status": "Planned" if p.planned else "Package present"} for p in visible],
            width="stretch", hide_index=True)
        for p in visible:
                st.button(f"View Product · {p.name}", key="table_" + p.key,
                    on_click=open_product, args=(p.key,))
    else:
        for start in range(0, len(visible), 3):
            cols = st.columns(3)
            for col, p in zip(cols, visible[start:start + 3]):
                with col:
                    st.subheader(p.name)
                    st.caption(f"{available(p.code)} · {available(p.category)}")
                    st.write(price_for(p, currency))
                    st.caption(f"Customer ZIP: {'Yes' if p.customer_path else 'No'} · Listing ZIP: {'Yes' if p.listing_path else 'No'}")
                    thumb = thumbnail_path(thumbnail_dir, p.key)
                    if thumb.is_file():
                        st.image(str(thumb), width=160)
                    elif p.images and not p.images[0].get("member"):
                        image = p.images[0]
                        try:
                            st.image(asset_bytes(image["oid"], image["size"]), width=160)
                        except SourceError:
                            st.caption("Image preview unavailable")
                    else:
                        st.caption("Image Not Available")
                    st.button("View Product", key="grid_" + p.key,
                        on_click=open_product, args=(p.key,))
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
    st.caption(f"{available(product.code)} · {'Planned' if product.planned else 'Primary package record'}")
    for conflict in product.conflicts:
        st.warning(conflict)
    identity = {"Name": product.name, "Code": product.code, "Slug": product.slug,
        "SKU": product.variants[0].get("sku") if product.variants else None, "Category": product.category,
        "Version": product.version, "Product type": product.product_type}
    st.header("Product identity")
    for label, value in identity.items():
        st.write(f"**{label}:** {available(value)}")
    st.header("Description")
    st.write(available(product.short_description))
    if product.description:
        # Repository text is displayed as code to preserve formatting without executing HTML.
        st.code(product.description, language=None)
    else:
        st.write("Not Available")
    for label, values in (("Features", product.features), ("Package contents", product.contents),
                          ("Intended audience", product.audience), ("Use cases", product.use_cases),
                          ("Technical specifications", product.specifications), ("Applicable frameworks", product.frameworks)):
        st.subheader(label)
        st.write("\n".join(values) if values else "Not Available")
    st.subheader("Licence terms")
    st.write(available(product.licence_terms))
    st.subheader("SEO")
    st.write(f"Title: {available(product.seo_title)}")
    st.write(f"Description: {available(product.seo_description)}")
    st.header("Pricing and licence variants")
    if product.variants:
        st.dataframe([{**v, "status": v.get("status") or "Not Verified"} for v in product.variants], hide_index=True, width="stretch")
    else:
        st.write("Not Available")
    st.header("Product images")
    if product.images:
        for image in product.images:
            try:
                image_bytes = read_archive_member(listing_bytes, image["member"]) if image["member"] and listing_bytes else asset_bytes(image["oid"], image["size"])
                dimensions = ""
                try:
                    from PIL import Image
                    from io import BytesIO
                    with Image.open(BytesIO(image_bytes)) as picture:
                        dimensions = f" · {picture.width} × {picture.height} px"
                except (ImportError, OSError, ValueError):
                    pass
                st.image(image_bytes, caption=image["filename"] + dimensions, width=320)
                with st.expander("View full-size " + image["filename"]):
                    st.image(image_bytes, caption=image["filename"] + dimensions)
                st.download_button("Download " + image["filename"], image_bytes, file_name=image["filename"], key="image_" + image["path"] + str(image["member"]))
            except SourceError as exc:
                st.warning(f"Image unavailable: {exc}")
    else:
        st.write("Not Available")
    st.header("Customer package")
    if product.customer_path:
        st.write(f"Filename: {Path(product.customer_path).name}")
        st.write(f"Version: {available(product.version)} · Size: {available(product.customer_size)} bytes")
        st.write("Repository-relative path:")
        st.code(product.customer_path, language=None)
        st.caption("Internal package reference. Customer delivery must use a server-side endpoint that checks payment and entitlement.")
        if st.button("Prepare administrator customer ZIP download"):
            try:
                st.session_state.customer_download = (product.key, asset_bytes(product.customer_oid, product.customer_size))
            except SourceError as exc:
                st.error(str(exc))
        prepared = st.session_state.get("customer_download")
        if prepared and prepared[0] == product.key:
            st.download_button("Download customer ZIP", prepared[1], file_name=Path(product.customer_path).name, mime="application/zip")
    else:
        st.write("Not Available")
    st.header("Listing package")
    if product.listing_path:
        st.code(product.listing_path, language=None)
        if listing_bytes:
            from catalogue_manager.services.product_catalogue import inspect_zip
            try:
                _, entries = inspect_zip(listing_bytes)
                documents = [e.filename for e in entries if not e.is_dir() and Path(e.filename).suffix.lower() in {".json", ".md", ".txt", ".pdf", ".docx", ".csv"} and e.file_size <= 5_000_000]
                if documents:
                    with st.expander("Listing documents"):
                        selected_document = st.selectbox("Document", documents)
                        document_bytes = read_archive_member(listing_bytes, selected_document, max_bytes=5_000_000)
                        st.download_button("Download selected listing document", document_bytes, file_name=Path(selected_document).name)
            except SourceError as exc:
                st.warning(f"Listing documents unavailable: {exc}")
            st.download_button("Download listing ZIP", listing_bytes, file_name=Path(product.listing_path).name, mime="application/zip")
    else:
        st.write("Not Available")
    st.header("Dibaa Trust registration")
    registration = {"Name": product.name, "Slug": product.slug, "SKU": product.variants[0].get("sku") if product.variants else None,
        "Description": product.description, "NGN price": price_for(product, "NGN"), "GBP price": price_for(product, "GBP"),
        "EUR price": price_for(product, "EUR"), "USD price": price_for(product, "USD"),
        "Product images": "\n".join(i["filename"] for i in product.images) or None,
        "Customer package reference": product.customer_path}
    for label, value in registration.items():
        st.write(label)
        st.code(str(available(value)), language=None)
    if st.button("Copy Product Information"):
        st.code("\n\n".join(f"{label}: {available(value)}" for label, value in registration.items()), language=None)
    st.caption("Source evidence: " + "; ".join(product.evidence))
