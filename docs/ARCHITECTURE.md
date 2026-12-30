# Architecture

Streamlit renders the internal administrator UI. The configuration layer parses environment variables and optional Streamlit secrets. Immutable typed models represent evidence-linked catalogue entities. The access gate allows local mode and denies hosted mode. `repositories/` and `services/` are empty boundaries for later read-only integration; no database or external calls are present.

Page IDs in `ui/navigation.py` are stable and independent of display labels. Batch 01 pages display development status and no fabricated metrics. Proposed visual tokens, not verified official brand colors: primary #5632B4, dark #39217D, background #FFFFFF, secondary #F7F7FA, text #171717, secondary text #64646F, border #E0E0E8, success #16803C, warning #A16207, error #B91C1C. Streamlit theme implements the core tokens; remaining tokens are reserved for future components. Layout is wide with native, accessible Streamlit controls.

## Batch 02 repository inventory

Read-only adapters in `repositories/source.py` enumerate immutable Git trees locally or with authenticated GitHub CLI API calls. The remote adapter expands truncated recursive trees by subtrees and marks unresolved truncation partial. `services/inventory.py` classifies paths conservatively and stores local snapshots in ignored `.local/inventory.json`. `services/refresh.py` counts entries only from two explicit JSON manifests. Refresh is user initiated; Streamlit reruns read the local snapshot without GitHub requests. Git object IDs are not file SHA-256 checksums. Sparse checkout absence is a local availability status, not remote absence.
