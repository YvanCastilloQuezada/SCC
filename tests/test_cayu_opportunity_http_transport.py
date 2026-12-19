from __future__ import annotations

import base64
import hashlib
import json
from unittest.mock import Mock, patch

import pytest

from scc_core.errors import RuntimeUnavailableError, ValidationError
from scc_core.runtime import CayuOpportunityHTTPTransport


def _response(payload):
    response = Mock()
    response.read.return_value = json.dumps(payload).encode("utf-8")
    response.__enter__ = Mock(return_value=response)
    response.__exit__ = Mock(return_value=False)
    return response


def test_opportunity_transport_reads_task_using_machine_bearer():
    transport = CayuOpportunityHTTPTransport(
        base_url="http://127.0.0.1:8081/app",
        bearer_token="machine-token",
    )
    with patch("scc_core.runtime.urlopen", return_value=_response({
        "id": "scc-opportunity-intent-1",
        "task_type": "scc.opportunity.evaluate",
        "status": "completed",
        "result": {"status": "READY_FOR_SCC_REVIEW"},
    })) as urlopen:
        result = transport.inspect_task("scc-opportunity-intent-1")

    assert result["id"] == "scc-opportunity-intent-1"
    request = urlopen.call_args.args[0]
    assert request.full_url.endswith(
        "/internal/scc/opportunity-evaluations/scc-opportunity-intent-1"
    )
    assert request.get_header("Authorization") == "Bearer machine-token"


def test_opportunity_transport_reads_and_hashes_exact_artifact_bytes():
    content = b'{"contract":"scc.opportunity.evaluation.v1"}'
    digest = hashlib.sha256(content).hexdigest()
    transport = CayuOpportunityHTTPTransport(
        base_url="https://cayu.internal/app",
        bearer_token="machine-token",
    )
    with patch("scc_core.runtime.urlopen", return_value=_response({
        "runtime_execution_id": "task-1",
        "artifact_id": "artifact-1",
        "artifact_store_id": "store-1",
        "content_digest_sha256": digest,
        "content_base64": base64.b64encode(content).decode("ascii"),
    })) as urlopen:
        result = transport.read_artifact("task-1", "artifact-1")

    assert result["content_bytes"] == content
    request = urlopen.call_args.args[0]
    assert request.full_url.endswith(
        "/internal/scc/opportunity-evaluations/task-1/artifacts/artifact-1"
    )


def test_opportunity_transport_rejects_artifact_digest_mismatch():
    transport = CayuOpportunityHTTPTransport(
        base_url="http://127.0.0.1:8081/app",
        bearer_token="machine-token",
    )
    with patch("scc_core.runtime.urlopen", return_value=_response({
        "content_digest_sha256": "0" * 64,
        "content_base64": base64.b64encode(b"actual").decode("ascii"),
    })):
        with pytest.raises(RuntimeUnavailableError, match="digest mismatch"):
            transport.read_artifact("task-1", "artifact-1")


def test_opportunity_transport_rejects_remote_plain_http_without_opt_in():
    with pytest.raises(ValidationError, match="HTTPS"):
        CayuOpportunityHTTPTransport(
            base_url="http://cayu.internal/app",
            bearer_token="machine-token",
        )
