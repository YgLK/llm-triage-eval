---
title: Private registry access
owner: platform
updated: 2025-06-17
environment: all
---

# Private registry access

All namespaces share one pull secret for the private registry.

## Pull secret

Use `registry-credentials`. Platform creates it in every namespace.

## Fix

If a pod can't pull, add `registry-credentials` to `imagePullSecrets` in the pod template and restart the Deployment.
