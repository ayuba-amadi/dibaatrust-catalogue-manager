# Standing development rules

- Treat the AA Kuraye source repository as read-only. Do not mutate Shopify or Dibaa Trust during catalogue extraction.
- Match products by exact source namespace and product code. Preserve historical and Volume 1 identities; do not merge similar codes or match solely by title.
- Never fabricate metadata, inventory, commercial prices, availability, or publication status. Unknown values remain unavailable, never zero.
- Preserve each licence variant, SKU, terms, and price independently.
- Keep field-level source provenance and verification status for every operational field.
- Protect credentials; use a dedicated least-privilege repository credential for future hosted access, never the developer GitHub CLI token.
- Validate archives before inspection: reject path traversal, symlinks and unsafe members; enforce compressed size, expanded size, file count, and decompression limits.
- Require explicit user approval before commit, push, deployment, publication, or external mutations.
- Test each development batch independently without live external mutations.
