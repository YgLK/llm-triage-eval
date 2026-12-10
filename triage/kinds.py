"""One spelling for each Kubernetes kind, whatever form a model or a user writes.

Scoring, patch validation, replay and the cluster tools all accept
`Deployment`, `deployments` and `deploy` as the same kind. They resolve it here
so the four can't drift apart.
"""

from __future__ import annotations

# Canonical (lowercase singular) kind -> (plural resource name, short names).
_KINDS: dict[str, tuple[str, tuple[str, ...]]] = {
    "pod": ("pods", ()),
    "service": ("services", ("svc",)),
    "endpoints": ("endpoints", ()),
    "endpointslice": ("endpointslices", ()),
    "event": ("events", ()),
    "configmap": ("configmaps", ("cm",)),
    "persistentvolumeclaim": ("persistentvolumeclaims", ("pvc",)),
    "secret": ("secrets", ()),
    "serviceaccount": ("serviceaccounts", ()),
    "deployment": ("deployments", ("deploy",)),
    "replicaset": ("replicasets", ("rs",)),
    "statefulset": ("statefulsets", ()),
    "daemonset": ("daemonsets", ()),
    "job": ("jobs", ()),
    "cronjob": ("cronjobs", ()),
}

_SPELLINGS: dict[str, str] = {
    spelling: kind
    for kind, (plural, short) in _KINDS.items()
    for spelling in (kind, plural, *short)
}


def canonical_kind(kind: str) -> str:
    """The lowercase singular kind: `Deployments` and `deploy` give `deployment`.

    A kind not in the table loses one trailing "s", so a regular plural of a
    kind added only for a replay still matches its singular. That is wrong for
    a kind that ends in "s" or has an irregular plural, such as `ingress` or
    `networkpolicies`. Give such a kind a row in the table first.
    """
    lowered = kind.strip().lower()
    return _SPELLINGS.get(lowered, lowered.removesuffix("s"))


def plural_kind(kind: str) -> str:
    """The plural resource name the API uses, or the lowered input if unknown."""
    lowered = kind.strip().lower()
    known = _SPELLINGS.get(lowered)
    return _KINDS[known][0] if known else lowered
