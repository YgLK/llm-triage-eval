---
title: Pulling images from the private registry
owner: platform
updated: 2026-10-06
environment: production
---

# Pulling images from the private registry

Service images live in the private registry at `localhost:5000/private/`. Pulls need a pull secret. A pod without a working one fails with `pull access denied` or `authorization failed` and goes into `ImagePullBackOff`.

## Pull secrets

Pull secrets are issued per team and were rotated in October 2026.

| Team | Services | Pull secret |
|---|---|---|
| payments | checkout, billing | regcred-payments-2026q4 |
| discovery | search | regcred-discovery-2026q4 |
| logistics | inventory | regcred-logistics-2026q4 |

A namespace only holds the secret of the team that owns it. The older shared secret `registry-credentials` was revoked in the rotation. It still exists in some namespaces, but the registry rejects it.

## Fix

Pods normally get the pull secret from their ServiceAccount. If new pods of a service can't pull, add the team's secret to the Deployment's pod template under `imagePullSecrets`, then tell platform so the ServiceAccount can be repaired. Do not change the image or the pull policy.
