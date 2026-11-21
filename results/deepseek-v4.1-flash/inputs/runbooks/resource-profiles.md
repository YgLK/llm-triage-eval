---
title: Resource profiles for services
owner: platform
updated: 2026-08-11
environment: production
---

# Resource profiles for services

Every container sets requests from one of these profiles. Namespace quotas are sized for them.

| Profile | CPU request | Memory request |
|---|---|---|
| standard-small | 100m | 64Mi |
| standard | 250m | 128Mi |
| standard-large | 500m | 256Mi |

## Rules

- Namespace ResourceQuotas are owned by the platform team. Do not edit them during an incident.
- If a rollout fails with `exceeded quota`, the requests are wrong, not the quota.
