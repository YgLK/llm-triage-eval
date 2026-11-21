---
title: A Service is not reachable
owner: platform
updated: 2026-06-30
environment: all
---

# A Service is not reachable

## Check

1. List the Service's endpoints. No endpoints means the selector matches no ready pods.
2. Compare the Service selector with the pod labels.
3. Compare the Service `targetPort` with the container port. A wrong `targetPort` still shows endpoints, but connections are refused.
4. Check the readiness of the pods behind the Service.

## Fix

Correct the Service selector or `targetPort`. Do not change pod labels on a running Deployment, because that orphans its pods.
