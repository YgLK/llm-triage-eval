---
title: First steps for CrashLoopBackOff
owner: platform
updated: 2026-05-12
environment: all
---

# First steps for CrashLoopBackOff

## Check

1. Read the previous container's log. The last lines before exit usually name the cause.
2. Look at the exit code and the last state in the pod status.
3. Compare the pod template with the last working release.

## Common causes

- A config value the service rejects at startup. The fix is service-specific, so look for that service's runbook.
- A missing ConfigMap or key.
- A liveness probe that kills a slow-starting container.

## Do not

Do not delete the Deployment or scale it to zero to clear the alert. That hides the fault and takes the service down.
