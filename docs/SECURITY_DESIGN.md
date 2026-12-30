# Security design

## Access

Local development uses loopback binding. The app denies `APP_ENV=hosted` regardless of `HOSTED_ACCESS_ENABLED`, because no authenticator exists. A future hosted release requires trusted identity provider integration, administrator authorization, secure sessions, CSRF protection where applicable, audit events, and deployment network controls before the gate can change. A dedicated least-privilege credential must read only the required private repository content. Never reuse the developer GitHub CLI token.

## Assets and ZIPs

Private repository references identify packages; administrator inspection may later verify their integrity, but must be access-controlled. Customer delivery is a separate, authorized endpoint that must verify payment and entitlement for the requested product and licence before issuing a short-lived download. Never expose permanent public ZIP URLs or credentials. No payment or customer delivery exists here.

Future ZIP processing must reject absolute paths, `..` traversal, symlinks, devices and duplicate or suspicious names; cap compressed bytes, expanded bytes, compression ratio, member count and processing time. Verify checksums and content types before using extracted assets. Avoid rendering repository HTML as trusted markup. Download caches and extracted assets must remain private and be excluded from Git.

## Secrets

Actual `secrets.toml`, `.env` and private assets are ignored. Configuration messages and representations omit secret values and machine paths. The sample secrets file contains placeholder configuration names only.

Batch 02 remote inventory uses the locally authenticated GitHub CLI only while local mode is active. It does not retrieve CLI tokens or download bulk packages. Hosted repository credentials remain a future server-side concern. Snapshots may contain private paths and must stay in ignored local state with restrictive permissions. The UI displays paths and Git object IDs as text, without private download URLs.

## Simplified catalogue viewer

Administrator ZIP downloads are limited to local loopback mode and require an explicit Prepare action. A selected blob is checked against the source Git object ID and configured size limit. Listing ZIP members are checked for traversal, symlinks, encryption, member count, expanded size and compression ratio before reading. Source HTML is displayed as literal text, not rendered. Product information and private package references stay in ignored local state. A future customer endpoint must authenticate, verify payment and exact entitlement, and fetch through a dedicated server-side least-privilege credential; this viewer cannot serve customers.

Metadata completion reads one selected primary listing ZIP at a time, validates its Git object ID and size, and applies archive member, expansion and decompression limits. It discards each ZIP after writing compact metadata and thumbnails under ignored `.local/`. It never reads customer ZIPs. The one differently named listing ZIP remains unpaired until it supplies an explicit source identity that can be reconciled with a primary customer package.
