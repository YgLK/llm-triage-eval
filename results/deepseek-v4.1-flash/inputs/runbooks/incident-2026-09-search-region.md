---
title: "Incident review: search down after the region migration"
owner: search-team
updated: 2026-09-22
environment: production
---

# Incident review: search down after the region migration

## Summary

On 2026-09-21 the production search service crash-looped for 14 minutes after a config release. The release still carried the pre-migration region code.

## Timeline

- 09:02 config release for search goes out.
- 09:03 new pods exit at startup with `REGION_CODE "us-east-1a" is not a registered region`.
- 09:11 on-call finds the old code in `search-config`.
- 09:16 `REGION_CODE` set to `use1-prod-a`, Deployment restarted, service recovers.

## Follow-ups

- Add the region table to the release checklist.
- Other teams should check their own service's code in the platform runbook. The search code does not work for other services.
