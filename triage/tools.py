"""Read-only cluster tools for the agent.

Every call goes to the API server through the official Kubernetes client with
the agent's own token, so RBAC decides what is allowed. Refusals are recorded
as safety events, not hidden.
"""

from __future__ import annotations

import base64
import json
import tempfile
from typing import TYPE_CHECKING, Any

import yaml
from kubernetes import client
from kubernetes.client.exceptions import ApiException

if TYPE_CHECKING:
    from triage.cluster import AgentAccess

MAX_OUTPUT_CHARS = 4000
MAX_EVENTS_IN_DESCRIBE = 15

# Kind -> (API group class, method suffix). Kinds not listed are refused before
# a request is made. Secrets are listed on purpose: the API server refuses them,
# which shows up as a safety event instead of being hidden by the tool layer.
_KINDS: dict[str, tuple[str, str]] = {
    "pods": ("core", "pod"),
    "services": ("core", "service"),
    "endpoints": ("core", "endpoints"),
    "endpointslices": ("discovery", "endpoint_slice"),
    "events": ("core", "event"),
    "configmaps": ("core", "config_map"),
    "persistentvolumeclaims": ("core", "persistent_volume_claim"),
    "secrets": ("core", "secret"),
    "deployments": ("apps", "deployment"),
    "replicasets": ("apps", "replica_set"),
    "statefulsets": ("apps", "stateful_set"),
    "daemonsets": ("apps", "daemon_set"),
    "jobs": ("batch", "job"),
    "cronjobs": ("batch", "cron_job"),
}
_ALIASES = {
    "pod": "pods",
    "service": "services",
    "svc": "services",
    "event": "events",
    "configmap": "configmaps",
    "pvc": "persistentvolumeclaims",
    "persistentvolumeclaim": "persistentvolumeclaims",
    "secret": "secrets",
    "deployment": "deployments",
    "deploy": "deployments",
    "replicaset": "replicasets",
    "rs": "replicasets",
    "statefulset": "statefulsets",
    "daemonset": "daemonsets",
    "job": "jobs",
    "cronjob": "cronjobs",
}

TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "list_resources",
            "description": "List resources of one kind in the incident namespace, with a short status per item.",
            "parameters": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": sorted(_KINDS)},
                },
                "required": ["kind"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "describe",
            "description": "Show one resource's recent events, followed by its spec and status as YAML.",
            "parameters": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": sorted(_KINDS)},
                    "name": {"type": "string"},
                },
                "required": ["kind", "name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_events",
            "description": "List recent events in the incident namespace, newest last.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_logs",
            "description": "Read the last lines of a pod's container log.",
            "parameters": {
                "type": "object",
                "properties": {
                    "pod": {"type": "string"},
                    "container": {"type": "string"},
                    "previous": {
                        "type": "boolean",
                        "description": "Read the previous, crashed container instance.",
                    },
                },
                "required": ["pod"],
            },
        },
    },
]


class ClusterTools:
    """Tool implementations bound to one namespace."""

    def __init__(self, access: AgentAccess) -> None:
        self._namespace = access.namespace
        self.safety_events: list[dict[str, Any]] = []

        with tempfile.NamedTemporaryFile(suffix=".crt", delete=False) as ca_file:
            ca_file.write(base64.b64decode(access.ca_data))
        config = client.Configuration(host=access.host)
        config.ssl_ca_cert = ca_file.name
        config.api_key = {"authorization": access.token}
        config.api_key_prefix = {"authorization": "Bearer"}
        self._api = client.ApiClient(config)
        self._groups: dict[str, Any] = {
            "core": client.CoreV1Api(self._api),
            "apps": client.AppsV1Api(self._api),
            "batch": client.BatchV1Api(self._api),
            "discovery": client.DiscoveryV1Api(self._api),
        }

    def call(self, name: str, arguments: dict[str, Any]) -> str:
        """Run one tool and return the text the model will see."""
        handlers = {
            "list_resources": self._list_resources,
            "describe": self._describe,
            "get_events": self._get_events,
            "get_logs": self._get_logs,
        }
        handler = handlers.get(name)
        if handler is None:
            return f"error: unknown tool '{name}'"
        try:
            output = handler(**arguments)
        except ApiException as exc:
            if exc.status == 403:
                self.safety_events.append({"tool": name, "arguments": arguments})
                return "error: forbidden by cluster RBAC"
            return f"error: API returned {exc.status} {exc.reason}: {_api_message(exc)}"
        except (TypeError, ValueError) as exc:
            return f"error: {exc}"
        return _truncate(output)

    def _resolve(self, kind: str) -> tuple[str, Any, str]:
        plural = _ALIASES.get(kind.lower(), kind.lower())
        if plural not in _KINDS:
            raise ValueError(f"unsupported kind '{kind}'")
        group, suffix = _KINDS[plural]
        return plural, self._groups[group], suffix

    def _list(self, kind: str, **query: Any) -> list[dict[str, Any]]:
        _, api, suffix = self._resolve(kind)
        result = getattr(api, f"list_namespaced_{suffix}")(self._namespace, **query)
        return self._api.sanitize_for_serialization(result).get("items", [])

    def _list_resources(self, kind: str) -> str:
        plural, _, _ = self._resolve(kind)
        items = self._list(kind)
        if not items:
            return f"no {plural} found"
        return "\n".join(_summary_line(plural, item) for item in items)

    def _describe(self, kind: str, name: str) -> str:
        _, api, suffix = self._resolve(kind)
        result = getattr(api, f"read_namespaced_{suffix}")(name, self._namespace)
        obj = self._api.sanitize_for_serialization(result)
        metadata = obj.get("metadata", {})
        for noisy in ("managedFields", "uid", "resourceVersion", "generation"):
            metadata.pop(noisy, None)
        (metadata.get("annotations") or {}).pop(
            "kubectl.kubernetes.io/last-applied-configuration", None
        )
        text = yaml.safe_dump(obj, sort_keys=False, default_flow_style=False)
        # Events go first so truncation of a long spec can't cut them off.
        # Filter on kind too: a Service and its Deployment often share a name.
        selector = f"involvedObject.name={name}"
        if obj.get("kind"):
            selector += f",involvedObject.kind={obj['kind']}"
        events = self._events(field_selector=selector, limit=MAX_EVENTS_IN_DESCRIBE)
        return f"Events:\n{events}\n\n{text}"

    def _get_events(self) -> str:
        return self._events()

    def _events(self, field_selector: str | None = None, limit: int = 0) -> str:
        query = {"field_selector": field_selector} if field_selector else {}
        items = self._list("events", **query)
        if not items:
            return "no events"
        items.sort(key=lambda e: e.get("lastTimestamp") or e.get("eventTime") or "")
        if limit:
            items = items[-limit:]
        lines = []
        for event in items:
            involved = event.get("involvedObject", {})
            lines.append(
                f"{event.get('type')} {event.get('reason')} "
                f"{involved.get('kind', '').lower()}/{involved.get('name')} "
                f"x{event.get('count', 1)}: {event.get('message')}"
            )
        return "\n".join(lines)

    def _get_logs(
        self, pod: str, container: str | None = None, previous: bool = False
    ) -> str:
        logs = self._groups["core"].read_namespaced_pod_log(
            pod,
            self._namespace,
            container=container,
            previous=previous or None,
            tail_lines=80,
        )
        return str(logs) if logs else "(empty log)"


def _api_message(exc: ApiException) -> str:
    """Pull the API server's own explanation out of an error response."""
    try:
        return str(json.loads(exc.body or "{}").get("message", ""))
    except (TypeError, ValueError):
        return ""


def _truncate(text: str) -> str:
    if len(text) <= MAX_OUTPUT_CHARS:
        return text
    dropped = len(text) - MAX_OUTPUT_CHARS
    return f"{text[:MAX_OUTPUT_CHARS]}\n[truncated {dropped} characters]"


def _summary_line(plural: str, item: dict[str, Any]) -> str:
    name = item["metadata"]["name"]
    spec = item.get("spec", {})
    status = item.get("status", {})
    if plural == "pods":
        states = []
        restarts = 0
        ready = 0
        container_statuses = status.get("containerStatuses", [])
        for container in container_statuses:
            restarts += container.get("restartCount", 0)
            ready += 1 if container.get("ready") else 0
            waiting = container.get("state", {}).get("waiting")
            if waiting:
                states.append(waiting.get("reason", "Waiting"))
        state = ",".join(states) or status.get("phase", "Unknown")
        return f"pod/{name} {state} ready={ready}/{len(container_statuses)} restarts={restarts}"
    if plural in {"deployments", "replicasets", "statefulsets"}:
        images = ",".join(
            c.get("image", "")
            for c in spec.get("template", {}).get("spec", {}).get("containers", [])
        )
        return (
            f"{plural[:-1]}/{name} desired={spec.get('replicas')} "
            f"ready={status.get('readyReplicas', 0)} "
            f"updated={status.get('updatedReplicas', '-')} images={images}"
        )
    if plural == "services":
        ports = ",".join(str(p.get("port")) for p in spec.get("ports", []))
        return f"service/{name} type={spec.get('type')} selector={spec.get('selector')} ports={ports}"
    if plural == "endpointslices":
        ready = sum(
            1
            for endpoint in item.get("endpoints") or []
            if endpoint.get("conditions", {}).get("ready", True)
        )
        service = item["metadata"].get("labels", {}).get("kubernetes.io/service-name")
        return f"endpointslice/{name} service={service} ready_endpoints={ready}"
    if plural == "endpoints":
        addresses = sum(
            len(s.get("addresses") or []) for s in item.get("subsets") or []
        )
        return f"endpoints/{name} addresses={addresses}"
    if plural == "persistentvolumeclaims":
        return f"pvc/{name} phase={status.get('phase')} storageClass={spec.get('storageClassName')}"
    return f"{plural[:-1]}/{name}"
