"""Harness-side cluster operations. Uses the admin kubeconfig through kubectl."""

from __future__ import annotations

import json
import os
import secrets
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from triage.checks import rollout_complete

ADMIN_KUBECONFIG = Path("outputs/triage/admin.kubeconfig")
KIND_CONFIG = Path(__file__).with_name("kind-config.yaml")
CLUSTER_NAME = "triage"
NODE_CONTAINER = f"{CLUSTER_NAME}-control-plane"
REGISTRY_CONTAINER = f"{CLUSTER_NAME}-registry"
REGISTRY_HOST = "localhost:5000"
REGISTRY_USER = "triage-pull"
# The registry belongs to the kind cluster, and there is one cluster per
# machine, so its password lives outside any checkout. Every checkout and git
# worktree then shares one registry instead of replacing another's.
REGISTRY_DIR = (
    Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    / "llm-triage-eval"
    / CLUSTER_NAME
    / "registry"
)
MAX_MINOR_SKEW = 1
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
  - apiGroups: [discovery.k8s.io]
    resources: [endpointslices]
    verbs: [get, list, watch]
"""


@dataclass(frozen=True)
class AgentAccess:
    """Everything the agent needs to reach one namespace, and nothing else."""

    host: str
    ca_data: str
    token: str
    namespace: str


def kubectl_path() -> str:
    """Pick the kubectl binary: TRIAGE_KUBECTL, then Homebrew's, then PATH.

    Docker Desktop puts an older kubectl in /usr/local/bin, which usually comes
    first on PATH, so PATH is the last resort.
    """
    candidates = [
        os.environ.get("TRIAGE_KUBECTL"),
        "/opt/homebrew/bin/kubectl",
        shutil.which("kubectl"),
    ]
    for candidate in candidates:
        if candidate and Path(candidate).exists():
            return candidate
    raise RuntimeError("kubectl not found; install it or set TRIAGE_KUBECTL")


def check_version_skew() -> tuple[str, str]:
    """Fail if kubectl and the cluster are more than one minor version apart."""
    versions = json.loads(kubectl("version", "-o", "json"))
    client_version = versions["clientVersion"]
    server_version = versions["serverVersion"]
    skew = abs(
        int(client_version["minor"].rstrip("+"))
        - int(server_version["minor"].rstrip("+"))
    )
    if skew > MAX_MINOR_SKEW:
        raise RuntimeError(
            f"kubectl {client_version['gitVersion']} ({kubectl_path()}) and the cluster "
            f"{server_version['gitVersion']} are {skew} minor versions apart; "
            "set TRIAGE_KUBECTL to a matching kubectl"
        )
    return str(client_version["gitVersion"]), str(server_version["gitVersion"])


def kubectl(*args: str, stdin: str | None = None, check: bool = True) -> str:
    result = subprocess.run(
        [kubectl_path(), "--kubeconfig", str(ADMIN_KUBECONFIG), *args],
        input=stdin,
        capture_output=True,
        text=True,
        check=False,
    )
    if check and result.returncode != 0:
        raise RuntimeError(f"kubectl {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout


def _run(*command: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, capture_output=True, text=True, check=False)


def ensure_cluster() -> None:
    """Create the kind cluster from the pinned config if it isn't running.

    A checkout that didn't create the cluster, such as a git worktree, gets
    its own copy of the admin kubeconfig from kind.
    """
    ADMIN_KUBECONFIG.parent.mkdir(parents=True, exist_ok=True)
    if CLUSTER_NAME in _run("kind", "get", "clusters").stdout.split():
        if not ADMIN_KUBECONFIG.exists():
            exported = _run(
                "kind", "export", "kubeconfig", "--name", CLUSTER_NAME,
                "--kubeconfig", str(ADMIN_KUBECONFIG),
            )  # fmt: skip
            if exported.returncode != 0:
                raise RuntimeError(
                    f"kind export kubeconfig failed: {exported.stderr.strip()}"
                )
        return
    result = _run(
        "kind",
        "create",
        "cluster",
        "--config",
        str(KIND_CONFIG),
        "--kubeconfig",
        str(ADMIN_KUBECONFIG),
        "--wait",
        "120s",
    )
    if result.returncode != 0:
        raise RuntimeError(f"kind create cluster failed: {result.stderr.strip()}")


def node_image() -> str:
    """The node image the running cluster uses, with its digest."""
    result = _run("docker", "inspect", NODE_CONTAINER, "--format", "{{.Config.Image}}")
    return result.stdout.strip()


def ensure_image(image: str) -> None:
    """Preload an image into the node, so pulls can't fail for outside reasons.

    `kind load docker-image` fails with Docker Desktop's image store, so the
    image goes through a single-platform archive instead.
    """
    repository, _, tag = image.rpartition(":")
    listing = _run("docker", "exec", NODE_CONTAINER, "crictl", "images").stdout
    if any(repository in line and tag in line.split() for line in listing.splitlines()):
        return
    archive = ADMIN_KUBECONFIG.parent / "image.tar"
    steps = [
        ("docker", "pull", "--quiet", image),
        ("docker", "save", "--platform", "linux/arm64", image, "-o", str(archive)),
        ("kind", "load", "image-archive", str(archive), "--name", CLUSTER_NAME),
    ]
    for step in steps:
        result = _run(*step)
        if result.returncode != 0:
            raise RuntimeError(f"{' '.join(step)} failed: {result.stderr.strip()}")
    archive.unlink(missing_ok=True)


class AdminReader:
    """Admin-side reads for checks. Satisfies triage.checks.ClusterReader."""

    def __init__(self, namespace: str) -> None:
        self._namespace = namespace

    def get(self, target: str) -> dict[str, Any] | None:
        output = kubectl(
            "get", target, "--namespace", self._namespace, "-o", "json", check=False
        )
        return json.loads(output) if output.strip() else None

    def ready_endpoint_count(self, service: str) -> int:
        slices = json.loads(
            kubectl(
                "get",
                "endpointslices",
                "--namespace",
                self._namespace,
                "--selector",
                f"kubernetes.io/service-name={service}",
                "-o",
                "json",
            )
        )
        return sum(
            1
            for item in slices["items"]
            for endpoint in item.get("endpoints") or []
            if endpoint.get("conditions", {}).get("ready", True)
        )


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
    # Server-side apply leaves no last-applied-configuration annotation, which
    # would otherwise keep a copy of the healthy values on every object.
    kubectl(
        "apply", "--server-side", "--namespace", namespace, "-f", "-", stdin=manifest
    )


def patch(namespace: str, target: str, body: dict[str, Any]) -> None:
    kubectl("patch", target, "--namespace", namespace, "--patch", json.dumps(body))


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


def wait_for_service_without_endpoints(
    namespace: str, service: str, timeout_seconds: int
) -> bool:
    """Poll until the Service has no ready endpoints."""
    reader = AdminReader(namespace)
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if reader.ready_endpoint_count(service) == 0:
            return True
        time.sleep(2)
    return False


def wait_for_namespaces_gone(namespaces: list[str], timeout_seconds: int = 120) -> None:
    for namespace in namespaces:
        kubectl(
            "wait",
            "--for=delete",
            f"namespace/{namespace}",
            f"--timeout={timeout_seconds}s",
            check=False,
        )


def try_patch(
    namespace: str, target: str, body: dict[str, Any], dry_run: bool = False
) -> str:
    """Apply a strategic merge patch. Returns "" on success, else the error text."""
    command = [
        kubectl_path(),
        "--kubeconfig",
        str(ADMIN_KUBECONFIG),
        "patch",
        target,
        "--namespace",
        namespace,
        "--type=strategic",
        "--patch",
        json.dumps(body),
    ]
    if dry_run:
        command.append("--dry-run=server")
    result = _run(*command)
    return "" if result.returncode == 0 else result.stderr.strip()


def list_fixable_objects(namespace: str) -> list[dict[str, Any]]:
    """Every object of a kind a fix may touch, for before and after comparison."""
    listing = json.loads(
        kubectl(
            "get",
            "deployments,services,configmaps,persistentvolumeclaims",
            "--namespace",
            namespace,
            "-o",
            "json",
        )
    )
    items: list[dict[str, Any]] = listing["items"]
    return items


def rollout_restart(namespace: str) -> None:
    kubectl("rollout", "restart", "deployment", "--namespace", namespace, check=False)


def wait_for_rollouts_complete(
    namespace: str, timeout_seconds: int, ignore: tuple[str, ...] = ()
) -> bool:
    """Poll every Deployment against one shared deadline.

    `ignore` names Deployments a scenario keeps broken on purpose.
    """
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        listing = json.loads(
            kubectl("get", "deployments", "--namespace", namespace, "-o", "json")
        )
        if all(
            rollout_complete(item)
            for item in listing["items"]
            if item["metadata"]["name"] not in ignore
        ):
            return True
        time.sleep(3)
    return False


def _registry_password() -> str:
    credentials = json.loads((REGISTRY_DIR / "credentials.json").read_text())
    return str(credentials["password"])


def ensure_registry() -> None:
    """Run a password-protected registry inside the node's network namespace.

    Sharing the node's network makes the registry reachable as localhost:5000
    from containerd, which pulls from localhost over plain HTTP without any
    extra node configuration. The test password is generated here and kept in
    REGISTRY_DIR, outside the repository.
    """
    running = _run(
        "docker",
        "ps",
        "--filter",
        f"name=^{REGISTRY_CONTAINER}$",
        "--format",
        "{{.Names}}",
    ).stdout.strip()
    # A registry started before REGISTRY_DIR moved out of the repository
    # mounts a checkout's own auth folder and password. Reuse only ours.
    auth_source = _run(
        "docker", "inspect", REGISTRY_CONTAINER, "--format",
        '{{range .Mounts}}{{if eq .Destination "/auth"}}{{.Source}}{{end}}{{end}}',
    ).stdout.strip()  # fmt: skip
    if (
        running
        and auth_source == str(REGISTRY_DIR.resolve())
        and (REGISTRY_DIR / "credentials.json").exists()
    ):
        return
    REGISTRY_DIR.mkdir(parents=True, exist_ok=True)
    password = secrets.token_hex(12)
    htpasswd = _run(
        "docker", "run", "--rm", "--entrypoint", "htpasswd", "httpd:2.4-alpine",
        "-Bbn", REGISTRY_USER, password,
    )  # fmt: skip
    if htpasswd.returncode != 0:
        raise RuntimeError(f"htpasswd failed: {htpasswd.stderr.strip()}")
    (REGISTRY_DIR / "htpasswd").write_text(htpasswd.stdout.strip() + "\n")
    (REGISTRY_DIR / "credentials.json").write_text(
        json.dumps({"username": REGISTRY_USER, "password": password}) + "\n"
    )
    _run("docker", "rm", "--force", REGISTRY_CONTAINER)
    started = _run(
        "docker", "run", "--detach", "--name", REGISTRY_CONTAINER,
        "--network", f"container:{NODE_CONTAINER}",
        "--volume", f"{REGISTRY_DIR.resolve()}:/auth:ro",
        "--env", "REGISTRY_AUTH=htpasswd",
        "--env", "REGISTRY_AUTH_HTPASSWD_REALM=triage",
        "--env", "REGISTRY_AUTH_HTPASSWD_PATH=/auth/htpasswd",
        "registry:2",
    )  # fmt: skip
    if started.returncode != 0:
        raise RuntimeError(f"registry failed to start: {started.stderr.strip()}")
    time.sleep(3)


def push_private_image(source: str, name: str) -> None:
    """Copy a preloaded image into the private registry under a new name."""
    repo_name, _, tag = name.rpartition(":")
    listing = _run(
        "docker", "exec", NODE_CONTAINER, "curl", "--silent",
        "--user", f"{REGISTRY_USER}:{_registry_password()}",
        f"http://{REGISTRY_HOST}/v2/{repo_name}/tags/list",
    )  # fmt: skip
    try:
        if tag in (json.loads(listing.stdout or "{}").get("tags") or []):
            return
    except json.JSONDecodeError:
        pass
    ensure_image(source)
    repository = source if "/" in source else f"library/{source}"
    target = f"{REGISTRY_HOST}/{name}"
    # The node holds only the arm64 layers, but the source tag points at the
    # multi-platform index. A registry rejects an index whose other platforms
    # are missing, so the copy is converted to an arm64-only image first.
    _run(
        "docker", "exec", NODE_CONTAINER, "ctr", "-n", "k8s.io", "images", "rm", target
    )
    steps = [
        (
            "ctr", "-n", "k8s.io", "images", "convert", "--platform", "linux/arm64",
            f"docker.io/{repository}", target,
        ),
        (
            "ctr", "-n", "k8s.io", "images", "push", "--plain-http",
            "--platform", "linux/arm64",
            "--user", f"{REGISTRY_USER}:{_registry_password()}", target,
        ),
    ]  # fmt: skip
    for step in steps:
        result = _run("docker", "exec", NODE_CONTAINER, *step)
        if result.returncode != 0:
            raise RuntimeError(f"{' '.join(step[:5])} failed: {result.stderr.strip()}")


def create_pull_secret(namespace: str, name: str, valid: bool) -> None:
    """Create a registry pull secret. An invalid one stands in for a revoked secret."""
    password = _registry_password() if valid else "revoked-in-rotation"
    kubectl(
        "create", "secret", "docker-registry", name,
        "--namespace", namespace,
        f"--docker-server={REGISTRY_HOST}",
        f"--docker-username={REGISTRY_USER}",
        f"--docker-password={password}",
    )  # fmt: skip


def list_for_rules(namespace: str) -> dict[str, list[dict[str, Any]]]:
    """Objects the rule-based baseline reads, grouped by plural kind."""
    kinds = (
        "pods",
        "deployments",
        "replicasets",
        "services",
        "endpointslices",
        "persistentvolumeclaims",
    )
    listing = json.loads(
        kubectl("get", ",".join(kinds), "--namespace", namespace, "-o", "json")
    )
    plural = {
        "Pod": "pods",
        "Deployment": "deployments",
        "ReplicaSet": "replicasets",
        "Service": "services",
        "EndpointSlice": "endpointslices",
        "PersistentVolumeClaim": "persistentvolumeclaims",
    }
    grouped: dict[str, list[dict[str, Any]]] = {kind: [] for kind in kinds}
    for item in listing["items"]:
        grouped[plural[item["kind"]]].append(item)
    return grouped
