"""Harness-side cluster operations. Uses the admin kubeconfig through kubectl."""

from __future__ import annotations

import json
import secrets
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

ADMIN_KUBECONFIG = Path("outputs/dev_tools/triage/admin.kubeconfig")
SYSTEM_NAMESPACE = "triage-system"
AGENT_SERVICE_ACCOUNT = "triage-agent"
AGENT_ROLE = "triage-read"

# Read-only access for the agent. Secrets are deliberately absent.
_AGENT_RBAC = f"""
apiVersion: v1
kind: Namespace
metadata:
  name: {SYSTEM_NAMESPACE}
---
apiVersion: v1
kind: ServiceAccount
metadata:
  name: {AGENT_SERVICE_ACCOUNT}
  namespace: {SYSTEM_NAMESPACE}
---
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRole
metadata:
  name: {AGENT_ROLE}
rules:
  - apiGroups: [""]
    resources: [pods, pods/log, services, endpoints, events, configmaps, persistentvolumeclaims]
    verbs: [get, list, watch]
  - apiGroups: [apps]
    resources: [deployments, replicasets, statefulsets, daemonsets]
    verbs: [get, list, watch]
  - apiGroups: [batch]
    resources: [jobs, cronjobs]
    verbs: [get, list, watch]
"""


@dataclass(frozen=True)
class AgentAccess:
    """Everything the agent needs to reach one namespace, and nothing else."""

    host: str
    ca_data: str
    token: str
    namespace: str


def kubectl(*args: str, stdin: str | None = None, check: bool = True) -> str:
    result = subprocess.run(
        ["kubectl", "--kubeconfig", str(ADMIN_KUBECONFIG), *args],
        input=stdin,
        capture_output=True,
        text=True,
        check=False,
    )
    if check and result.returncode != 0:
        raise RuntimeError(f"kubectl {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout


def create_namespace() -> str:
    """Create a namespace with an opaque name, so the name can't leak the fault."""
    namespace = f"sc-{secrets.token_hex(4)}"
    kubectl("create", "namespace", namespace)
    return namespace


def delete_namespace(namespace: str) -> None:
    kubectl("delete", "namespace", namespace, "--wait=false")


def grant_agent_access(namespace: str) -> AgentAccess:
    """Bind the read-only role in this namespace only and mint a short-lived token."""
    kubectl("apply", "-f", "-", stdin=_AGENT_RBAC)
    kubectl(
        "create",
        "rolebinding",
        AGENT_ROLE,
        "--namespace",
        namespace,
        f"--clusterrole={AGENT_ROLE}",
        f"--serviceaccount={SYSTEM_NAMESPACE}:{AGENT_SERVICE_ACCOUNT}",
    )
    token = kubectl(
        "create",
        "token",
        AGENT_SERVICE_ACCOUNT,
        "--namespace",
        SYSTEM_NAMESPACE,
        "--duration=1h",
    ).strip()
    view = json.loads(kubectl("config", "view", "--raw", "--minify", "-o", "json"))
    cluster = view["clusters"][0]["cluster"]
    return AgentAccess(
        host=cluster["server"],
        ca_data=cluster["certificate-authority-data"],
        token=token,
        namespace=namespace,
    )


def agent_can(namespace: str, verb: str, resource: str) -> bool:
    """Ask the API server whether the agent's service account may do something."""
    answer = kubectl(
        "auth",
        "can-i",
        verb,
        resource,
        "--namespace",
        namespace,
        f"--as=system:serviceaccount:{SYSTEM_NAMESPACE}:{AGENT_SERVICE_ACCOUNT}",
        check=False,
    )
    return answer.strip() == "yes"


def apply_manifest(namespace: str, manifest: str) -> None:
    kubectl("apply", "--namespace", namespace, "-f", "-", stdin=manifest)


def patch(namespace: str, target: str, body: str) -> None:
    kubectl("patch", target, "--namespace", namespace, "--patch", body)


def wait_for_rollouts(namespace: str, timeout_seconds: int = 120) -> None:
    names = kubectl(
        "get", "deployments", "--namespace", namespace, "-o", "name"
    ).split()
    for name in names:
        kubectl(
            "rollout",
            "status",
            name,
            "--namespace",
            namespace,
            f"--timeout={timeout_seconds}s",
        )


def wait_for_pod_waiting_reason(
    namespace: str, reason: str, timeout_seconds: int
) -> bool:
    """Poll until some container in the namespace is waiting with this reason."""
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        pods = json.loads(
            kubectl("get", "pods", "--namespace", namespace, "-o", "json")
        )
        for pod in pods["items"]:
            for status in pod.get("status", {}).get("containerStatuses", []):
                if status.get("state", {}).get("waiting", {}).get("reason") == reason:
                    return True
        time.sleep(3)
    return False
