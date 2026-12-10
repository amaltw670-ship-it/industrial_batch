# Industrial Batch Verification

Source code for an adaptive edge–cloud industrial inspection prototype using a Raspberry Pi and replicated cloud inference servers.

> 🔴 **Security Notice: Sensitive information has been removed from the source code. Sensitive configuration values and credentials are supplied externally through environment variables or secure local mechanisms and are not included in this repository.**

## Source layout

- `edge/`: YOLO11n inference, adaptive task offloading, and the cloud monitoring agent.
- `cloud/inference/`: shared YOLO11m inference API for both application servers (VM1 and VM2).
- `cloud/gateway/`: monitoring application, database access module, and API authentication service for VM3, plus a WAF configuration example (`Caddyfile.example`).
- `cloud/database/`: PostgreSQL table definitions, constraints, and indexes for the database hosted on VM2.
- `tests/postman/`: API and security test collection (14 requests).
- `experiments/`: concurrent inference evaluation script.

## Source-only release

This repository intentionally excludes live deployment configuration, credentials, certificates, private keys, model weights, database records, and runtime logs. The repository contains application source code, not a complete deployment package. Original project infrastructure is not modified.

Configuration is supplied externally. The edge code uses `CLOUD_URL` (HTTPS only), `INFERENCE_TOKEN_FILE`, optional `EDGE_MODEL_PATH`, and `MONITOR_DEVICE_TOKEN` (or interactive input). The inference application uses `SERVER_ID` (`vm1` or `vm2` for dashboard grouping). The gateway uses `TOKEN_HASH`, `OPERATOR_PASSWORD`, `VIEWER_PASSWORD`, `DEVICE_TOKEN`, and `MONITOR_SETTINGS_PATH`. Database connections use `DB_HOST`, `DB_NAME`, `DB_USER`, `DB_SSLROOTCERT`, `DB_SSLCERT`, and `DB_SSLKEY`, with any required database password supplied through a secure external libpq mechanism. TLS server identity verification and required channel binding are retained. Never commit real values or credential files.

Requirements list the principal Python packages at the versions recorded in the supplied environment. CPU-only PyTorch wheels may require the official PyTorch CPU package index. Dependencies and runtime operation have not been independently validated in this source-only release.

## Web application firewall

`cloud/gateway/Caddyfile.example` documents the Coraza WAF configuration used on VM3, including the embedded OWASP Core Rule Set and active rule enforcement (`SecRuleEngine On`). It is a configuration excerpt, not a complete deployment file; live routing and network addresses are excluded. The example requires a Caddy build containing the Coraza module.

## API testing

Import the collection under `tests/postman/` into Postman. The original collection retains the live gateway hostname and backend identifiers. Before running tests, change the request URLs to an authorized isolated test system and configure its backend identifiers and credentials locally; never commit populated variables or export secrets. Select a local JPEG for the inference request. Negative authorization tests may change settings if the system is misconfigured; do not run them against production. The collection contains expected assertions, not execution records. No live requests were made to validate this release.


## Concurrent inference experiment

The script under `experiments/` preserves the original experimental design: three simulated stations, 30 rounds, three concurrent requests per round, a three-second interval, and a 7,000 ms RTT reference target. It records response validity, decision correctness, backend distribution and latency statistics. It uses a local JPEG showing exactly two bottles rather than downloading a live camera frame; no dashboard credentials are required. The expected counts are 2, 3 and 2.

Use an authorized, isolated HTTPS test system. Set `CLOUD_URL` locally, install the dependencies in `experiments/requirements.txt`, then run `python experiments/concurrent_test.py /path/to/two-bottles.jpg` from the repository root. Enter the inference token interactively. Backend labels `vm1` and `vm2` correspond to the configurable `SERVER_ID` values in the inference application. The test generates local CSV files and an image copy in a timestamped results directory; do not publish these raw outputs without review. This script is not a record of the original experimental measurements. No live requests were made to verify this version.
