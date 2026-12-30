# Data model

`ProductIdentity` uses an internal ID plus exact `(namespace, product_code)` source key. Historical and Volume 1 are separate namespaces. Product names, slugs, categories, subcategories, and versions can be unavailable. Do not infer cross-catalogue equivalence from titles.

`ProductDescription` stores descriptions, features, benefits, deliverables, audience, usage, and specifications. `Licence` retains variant ID, name, SKU, terms, and restrictions. `Price` references a licence, uses finite `Decimal` values, and represents missing amounts as `None`; zero is a real amount. Approval and provenance remain separate.

`MediaAsset` tracks source-relative and optional archive-member paths, type, filename, MIME, size, checksum, and availability. `ProductPackage` tracks customer or listing ZIP references, version, size, SHA-256, integrity and source commit. References are private paths, not public URLs. `MigrationRecord` holds target identity, URL, statuses, date and notes. `SourceProvenance` records repository, branch, commit, file, member, field and verification status.

The models are a foundation; ingestion must attach field-level provenance before operational use. Unknown fields remain unavailable. ZIP presence alone does not establish readiness.

## Inventory snapshot

`FileRecord` keeps repository, branch, commit, safe relative path, filename, extension, classification, optional byte size, Git OID, exact product code if evident, namespace, availability, confidence, path evidence, verification and review flag. `Snapshot` keeps an ID, UTC timestamp, completeness, files, derived metrics and sanitized limitations. File SHA-256 remains unavailable until contents are verified. The historical and Volume 1 manifest counts are entries, not completed products. Completion, commercial approval and migration readiness remain unavailable.
