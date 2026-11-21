---
title: Region codes for production services
owner: platform
updated: 2026-09-18
environment: production
---

# Region codes for production services

Every production service reads `REGION_CODE` from its `<service>-config` ConfigMap and checks it against the region registry at startup. A service whose code is not registered exits immediately, so the pods go into `CrashLoopBackOff` with this log line:

`FATAL: REGION_CODE "<value>" is not a registered region for this service. Refusing to start.`

## Current codes

The codes changed in the September 2026 region migration. Codes from before the migration are no longer registered.

| Service | REGION_CODE |
|---|---|
| checkout | euc2-prod-a |
| billing | euc2-prod-b |
| search | use1-prod-a |
| inventory | use1-prod-b |

Each service has its own code. A code that is valid for one service is rejected by the others.

## Fix

Set `REGION_CODE` in the service's ConfigMap to the value in the table, then restart the Deployment. Do not remove the startup check and do not edit the container command.
