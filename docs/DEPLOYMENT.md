# Private Streamlit Community Cloud deployment

This preparation creates a 4.8 MB release bundle under `data/`: 259 catalogue rows (59 existing products and 200 optional planned entries) plus 58 small thumbnails. It is necessary application data, reviewed for private-repository use. It contains no customer ZIP, original listing ZIP, GitHub credential, or local absolute path. Ignored `.local/` remains a runtime cache and must never be committed. Hosted restarts read `data/catalogue.json` and `data/thumbnails/` directly; they do not require the source checkout, GitHub CLI, or inventory enumeration.

## Before deployment

1. Create a **private** GitHub repository named `ayuba-amadi/dibaatrust-catalogue-manager`. Review the staged files and keep the app repository private because it contains derived commercial product metadata.
2. In GitHub, create a fine-grained token limited to the single private repository `ayuba-amadi/aa-kuraye-shopify` with **Contents: Read-only**. Do not use the developer GitHub CLI token. Store it only as `GITHUB_READ_TOKEN` in Streamlit Community Cloud Secrets.
3. Configure a Google OpenID Connect client. Register `https://dibaatrust-catalogue-manager.streamlit.app/oauth2callback` as its authorized redirect URI. Set its client ID and secret, a strong random `cookie_secret`, and the exact admin email allowlist in Cloud Secrets. Use `.streamlit/secrets.toml.example` as a names-only template; never commit real secrets. If the requested subdomain is unavailable, use the actual app URL in both the OIDC client and `redirect_uri`.
4. Deploy the private repository's `main` branch with entry point `app.py`. Choose a supported Python 3.12 runtime in Advanced settings. Paste real secrets into the Cloud Secrets field. Set the app's Sharing setting to **Only specific people can view this app** and invite only administrators. Do not make the app public.
5. After deployment, verify a signed-out visitor cannot see catalogue data, a non-allowlisted account is denied, an allowed account can browse products, and one selected image and one administrator ZIP download work. The app must remain private even with its own OIDC gate.

Hosted mode is the default and fails closed unless `HOSTED_ACCESS_ENABLED`, OIDC configuration, a verified allowlisted administrator, and the read-only GitHub token are present. The GitHub token is used only on the server for selected original images and ZIPs; no private GitHub URL or token is rendered. Customer delivery to buyers remains outside this app and requires payment and entitlement checks.

## Exact terminal commands when you approve publication

```bash
cd ~/Documents/GitHub/dibaatrust-catalogue-manager
.venv/bin/python scripts/build_deployment_bundle.py
.venv/bin/python -m pytest -q
.venv/bin/python -m pip check
git add .gitignore .streamlit/config.toml .streamlit/secrets.toml.example AGENTS.md README.md SECURITY.md app.py data docs pyproject.toml requirements.txt requirements-dev.txt scripts src tests
git diff --cached --stat
git commit -m "Prepare private Dibaa Trust catalogue deployment"
git branch -M main
gh repo create ayuba-amadi/dibaatrust-catalogue-manager --private --source=. --remote=origin
git push -u origin main
```

Then deploy through Streamlit Community Cloud's web interface using the settings above. None of these publication commands are executed during preparation.
