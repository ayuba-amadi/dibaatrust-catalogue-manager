# Dibaa Trust Product Catalogue

Private internal Streamlit viewer for manually registering AA Kuraye products on Dibaa Trust. The two pages are Product Catalogue and Product Details. No storefront publication or customer delivery occurs here.

The checked-in `data/catalogue.json` and `data/thumbnails/` are compact, reviewable release data for 59 existing package products and 200 optional planned entries. The source commit is fixed in the bundle. Hosted restarts read that bundle without a local checkout, GitHub CLI session, inventory snapshot, or bulk ZIP processing. Selected original images, listing ZIPs, and administrator-requested customer ZIPs are fetched server-side from the private source repository using a fine-grained read-only token.

Hosted mode is the default and requires OIDC sign-in, a verified admin email on the allowlist, and the source repository credential in Streamlit Secrets. Missing configuration denies access. The private Community Cloud app setting is an additional access boundary. The release bundle contains no credentials or ZIP packages. Source prices are labelled Not Verified; missing information remains Not Available.

For local loopback development with the existing `.venv` and ignored `.local/` inventory cache:

```bash
APP_ENV=local .venv/bin/python -m streamlit run app.py --server.address 127.0.0.1
```

Run tests with `.venv/bin/python -m pytest -q`. See [deployment instructions](docs/DEPLOYMENT.md) for secrets, repository setup, and commands to run only after approval.
