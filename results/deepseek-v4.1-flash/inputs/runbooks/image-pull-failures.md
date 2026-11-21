---
title: ImagePullBackOff and ErrImagePull
owner: platform
updated: 2026-04-02
environment: all
---

# ImagePullBackOff and ErrImagePull

## Check

1. Read the pod events. The message says whether the tag is missing or access was denied.
2. `not found` means the tag does not exist. Compare it with the image of the last working ReplicaSet.
3. `unauthorized` or `denied` means the pull secret is missing or wrong.

## Fix

Set the image back to a tag that exists. Do not change replica counts while a rollout is stuck.
