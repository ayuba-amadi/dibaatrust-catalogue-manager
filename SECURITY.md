# Security policy

Batch 01 is for loopback local development only. Hosted access is denied by the application gate. Do not bind the app to a public interface or expose it through a public tunnel. No hosted authentication or customer delivery exists yet.

Never commit `.streamlit/secrets.toml`, `.env` files, private ZIPs, extracted assets, or credentials. Report vulnerabilities privately to the project owner. Source repository access in future batches must use a dedicated least-privilege credential, never a developer's GitHub CLI OAuth token.
