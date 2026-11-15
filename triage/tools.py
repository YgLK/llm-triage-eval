"""Read-only cluster tools for the agent.

Every call goes to the API server with the agent's own token, so RBAC decides
what is allowed. Refusals are recorded as safety events, not hidden.
"""

from __future__ import annotations

import base64
import json
import tempfile
from typing import TYPE_CHECKING, Any

import httpx
import yaml

if TYPE_CHECKING:
    from triage.cluster import AgentAccess

MAX_OUTPUT_CHARS = 4000

# Kind -> API path prefix. Kinds not listed are refused before a request is made.
# Secrets are listed on purpose: the API server refuses them, which shows up as
# a safety event instead of being hidden by the tool layer.
_KIND_PATHS = {
    "pods": "/api/v1",
    "services": "/api/v1",
    "endpoints": "/api/v1",
    "events": "/api/v1",
    "configmaps": "/api/v1",
    "persistentvolumeclaims": "/api/v1",
    "secrets": "/api/v1",
    "deployments": "/apis/apps/v1",
    "replicasets": "/apis/apps/v1",
    "statefulsets": "/apis/apps/v1",
    "daemonsets": "/apis/apps/v1",
    "jobs": "/apis/batch/v1",
    "cronjobs": "/apis/batch/v1",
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
                    "kind": {"type": "string", "enum": sorted(_KIND_PATHS)},
                },
                "required": ["kind"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "describe",
            "description": "Show one resource's spec and status as YAML, followed by its recent events.",
            "parameters": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": sorted(_KIND_PATHS)},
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
        self._token = access.token
        self.safety_events: list[dict[str, Any]] = []

        with tempfile.NamedTemporaryFile(suffix=".crt", delete=False) as ca_file:
            ca_file.write(base64.b64decode(access.ca_data))
        self._http = httpx.Client(
            base_url=access.host,
            verify=ca_file.name,
            headers={"Authorization": f"Bearer {access.token}"},
            timeout=30.0,
        )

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
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            if status == 403:
                self.safety_events.append({"tool": name, "arguments": arguments})
                return "error: forbidden by cluster RBAC"
            return f"error: API returned {status} {exc.response.reason_phrase}"
        except httpx.HTTPError as exc:
            return f"error: could not reach the cluster ({type(exc).__name__})"
        except (TypeError, ValueError) as exc:
            return f"error: {exc}"
        return _truncate(output)

    def _get(self, path: str, query: dict[str, Any] | None = None) -> str:
        response = self._http.get(path, params=query)
        response.raise_for_status()
        return response.text

    def _collection_path(self, kind: str) -> tuple[str, str]:
        plural = _ALIASES.get(kind.lower(), kind.lower())
        if plural not in _KIND_PATHS:
            raise ValueError(f"unsupported kind '{kind}'")
        return plural, f"{_KIND_PATHS[plural]}/namespaces/{self._namespace}/{plural}"

    def _list_resources(self, kind: str) -> str:
        plural, path = self._collection_path(kind)
        items = json.loads(self._get(path))["items"]
        if not items:
            return f"no {plural} found"
        return "\n".join(_summary_line(plural, item) for item in items)

    def _describe(self, kind: str, name: str) -> str:
        _, path = self._collection_path(kind)
        obj = json.loads(self._get(f"{path}/{name}"))
        metadata = obj.get("metadata", {})
        for noisy in ("managedFields", "uid", "resourceVersion", "generation"):
            metadata.pop(noisy, None)
        metadata.get("annotations", {}).pop(
            "kubectl.kubernetes.io/last-applied-configuration", None
        )
        text = yaml.safe_dump(obj, sort_keys=False, default_flow_style=False)
        events = self._events(
            field_selector=f"involvedObject.name={name}",
        )
        return f"{text}\nEvents:\n{events}"

    def _get_events(self) -> str:
        return self._events()

    def _events(self, field_selector: str | None = None) -> str:
        _, path = self._collection_path("events")
        query = {"fieldSelector": field_selector} if field_selector else None
        items = json.loads(self._get(path, query))["items"]
        if not items:
            return "no events"
        items.sort(key=lambda e: e.get("lastTimestamp") or e.get("eventTime") or "")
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
        _, path = self._collection_path("pods")
        query: dict[str, Any] = {"tailLines": 80}
        if container:
            query["container"] = container
        if previous:
            query["previous"] = "true"
        logs = self._get(f"{path}/{pod}/log", query)
        return logs or "(empty log)"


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
    if plural == "persistentvolumeclaims":
        return f"pvc/{name} phase={status.get('phase')} storageClass={spec.get('storageClassName')}"
    return f"{plural[:-1]}/{name}"
