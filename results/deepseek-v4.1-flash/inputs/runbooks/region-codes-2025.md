---
title: Region codes per service
owner: platform
updated: 2025-03-04
environment: production
---

# Region codes per service

Services read `REGION_CODE` from their ConfigMap. Use the code for the zone the service runs in.

## Codes

| Service | REGION_CODE |
|---|---|
| checkout | eu-central-1a |
| billing | eu-central-1b |
| search | us-east-1a |
| inventory | us-east-1b |

## Changing a code

Edit the ConfigMap and restart the Deployment. Pods pick the value up at startup.
