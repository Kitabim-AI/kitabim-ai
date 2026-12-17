# deploy

## Overview
Deployment scripts, orchestration tooling, and environment configurations for running Kitabim across development and production environments.

## Subdirectories & Boundaries
- [local](./local/README.md) - Local Docker Compose automation scripts, container lifecycle management, and database migration execution.
- `gcp/` - Production Google Cloud Compute Engine (`kitabim-prod`, `us-south1-c`) deployment scripts (`scripts/deploy.sh` tunneling via `--tunnel-through-iap`), Docker Compose stack (`docker-compose.yml` with keyless GCE Attached Service Account `ai-kitabim-prod-sa` and Cloud SQL Direct TLS `/etc/cloudsql/server-ca.pem` mount), and Single-VM Nginx TLS 1.3 reverse proxy (`nginx/conf.d/kitabim.conf` running on `nginx:1.28-alpine` OpenSSL 3.5+ with hybrid post-quantum `X25519MLKEM768` key exchange).
