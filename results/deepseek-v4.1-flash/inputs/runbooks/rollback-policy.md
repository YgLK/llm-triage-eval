---
title: Rollback policy
owner: platform
updated: 2026-07-07
environment: production
---

# Rollback policy

Prefer rolling forward with a corrected release. A rollback is acceptable when the previous release is known to be good and the fix is not obvious within ten minutes.

## Notes

- A rollback of the Deployment does not roll back ConfigMaps. Config values have to be corrected by hand.
- Record every rollback in the incident channel.
