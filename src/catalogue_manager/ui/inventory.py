"""Read-only inventory presentation with safe text and native filters."""
import streamlit as st
from catalogue_manager.services.inventory import Classification, Snapshot, filter_files


def _display(value):
    return "Unavailable" if value is None else value


def show_overview(snapshot: Snapshot):
    st.caption(f"Source: {snapshot.repository} · Branch: {snapshot.branch} · Commit: {snapshot.commit}")
    st.caption(f"Last refresh (UTC): {snapshot.timestamp_utc} · Inventory: {'Complete' if snapshot.complete else 'Partial'}")
    if not snapshot.complete:
        st.warning("Inventory is partial. Counts reflect enumerated evidence only.")
    labels = (
        ("customer_packages", "Customer ZIP files"), ("listing_packages", "Listing ZIP files"),
        ("product_images", "Standalone product images"), ("historical_catalogue_records", "Historical catalogue entries"),
        ("volume_1_catalogue_records", "Volume 1 catalogue entries"), ("manual_review", "Assets requiring review"),
    )
    for key, label in labels:
        st.metric(label, _display(snapshot.metrics.get(key)))
    st.caption("Catalogue entries are not verified completed, commercially approved, or migration-ready products.")
    if snapshot.errors:
        st.warning("; ".join(snapshot.errors))


def show_files(snapshot: Snapshot, fixed_classification: str | None = None):
    search = st.text_input("Search filename or path", key="inventory_search")
    classification = fixed_classification or st.selectbox("Classification", ["All"] + [item.value for item in Classification], key="inventory_class")
    extensions = sorted({item.extension for item in snapshot.files})
    extension = st.selectbox("Extension", ["All"] + extensions, key="inventory_extension")
    namespace = st.selectbox("Catalogue namespace", ["All", "historical", "volume_1"], key="inventory_namespace")
    availability = st.selectbox("Availability", ["All", "local", "remote", "sparse_unavailable"], key="inventory_availability")
    rows = filter_files(snapshot.files, search, classification, extension, namespace, availability)
    st.caption(f"{len(rows)} matching file records · Git object IDs are not SHA-256 checksums")
    st.dataframe([{"Path": item.path, "Classification": item.classification, "Extension": item.extension,
        "Size (bytes)": item.size_bytes, "Namespace": item.namespace, "Availability": item.availability,
        "Product code": item.product_code, "Git object ID": item.git_oid, "Source commit": item.commit,
        "Evidence": item.evidence, "Review": item.manual_review} for item in rows], use_container_width=True, hide_index=True)
