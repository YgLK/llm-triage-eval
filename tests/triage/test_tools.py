"""Offline tests for the cluster tools: what a bad argument turns into."""

from __future__ import annotations

import base64

from triage.cluster import AgentAccess
from triage.tools import ClusterTools


def test_a_kind_that_is_not_a_string_is_an_error_the_model_can_read() -> None:
    access = AgentAccess(
        host="https://127.0.0.1:1",
        ca_data=base64.b64encode(b"unused").decode(),
        token="unused",
        namespace="sc-test",
    )
    result = ClusterTools(access).call("list_resources", {"kind": 5})
    assert result == "error: unsupported kind '5'"
