---
title: Region codes for staging services
owner: platform
updated: 2026-09-20
environment: staging
---

# Region codes for staging services

Staging uses its own region registry. Production codes are rejected in staging, and staging codes are rejected in production.

## Current codes

| Service | REGION_CODE |
|---|---|
| checkout | euc2-stg-a |
| billing | euc2-stg-b |
| search | use1-stg-a |
| inventory | use1-stg-b |

## Fix

Set `REGION_CODE` in the service's ConfigMap in the staging namespace and restart the Deployment.
