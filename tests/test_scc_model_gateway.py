from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from scc_core.copilot import CopilotMessage, CopilotToolCall
from scc_core.errors import ValidationError
from scc_core.model_gateway import ModelGatewayError, OpenAICompatibleModel


class FakeHTTPResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, limit=-1):
        return self.payload[:limit]


class OpenAICompatibleModelTests(unittest.TestCase):
    def setUp(self):
        self.model = OpenAICompatibleModel(
            base_url="http://127.0.0.1:8080/v1",
            model="local-model",
            timeout_seconds=5,
        )

    def test_sends_openai_tool_call_protocol_and_parses_response(self):
        response = {
            "choices": [{"message": {
                "content": "Consultaré SCC.",
                "tool_calls": [{
                    "id": "call-1",
                    "type": "function",
                    "function": {
                        "name": "scc.list_projects",
                        "arguments": "{\"limit\":10}",
                    },
                }],
            }}]
        }
        with patch("scc_core.model_gateway.urlopen",
                   return_value=FakeHTTPResponse(json.dumps(response).encode())) as mocked:
            turn = self.model.complete(
                messages=(CopilotMessage("system", "policy"),
                          CopilotMessage("user", "lista"),
                          CopilotMessage("assistant", "", tool_calls=(
                              CopilotToolCall("old-call", "scc.list_projects", {"limit": 2}),
                          )),
                          CopilotMessage("tool", "{\"ok\":true}",
                                         tool_call_id="old-call", name="scc.list_projects")),
                tools=({"name": "scc.list_projects", "description": "List",
                        "parameters": {"type": "object"}},),
            )
        self.assertEqual(turn.content, "Consultaré SCC.")
        self.assertEqual(turn.tool_calls[0].arguments, {"limit": 10})
        request = mocked.call_args.args[0]
        sent = json.loads(request.data.decode())
        self.assertEqual(sent["messages"][2]["role"], "assistant")
        self.assertEqual(sent["messages"][2]["tool_calls"][0]["id"], "old-call")
        self.assertEqual(sent["messages"][3]["role"], "tool")
        self.assertEqual(sent["messages"][3]["tool_call_id"], "old-call")
        self.assertEqual(sent["tools"][0]["type"], "function")

    def test_local_endpoint_does_not_require_api_key(self):
        with patch("scc_core.model_gateway.urlopen",
                   return_value=FakeHTTPResponse(b'{"choices":[{"message":{"content":"ok"}}]}')) as mocked:
            self.model.complete(messages=(CopilotMessage("user", "hi"),), tools=())
        self.assertIsNone(mocked.call_args.args[0].get_header("Authorization"))

    def test_provider_response_is_size_bounded(self):
        with patch("scc_core.model_gateway.urlopen",
                   return_value=FakeHTTPResponse(b"x" * (1_048_577))):
            with self.assertRaises(ModelGatewayError):
                self.model.complete(messages=(CopilotMessage("user", "hi"),), tools=())

    def test_invalid_tool_arguments_are_rejected(self):
        payload = {"choices": [{"message": {"content": None, "tool_calls": [{
            "id": "c1", "function": {"name": "scc.list_projects", "arguments": "[]"}
        }]}}]}
        with patch("scc_core.model_gateway.urlopen",
                   return_value=FakeHTTPResponse(json.dumps(payload).encode())):
            with self.assertRaises(ModelGatewayError):
                self.model.complete(messages=(CopilotMessage("user", "hi"),), tools=())

    def test_endpoint_and_limits_are_validated(self):
        with self.assertRaises(ValidationError):
            OpenAICompatibleModel(base_url="file:///tmp", model="x")
        with self.assertRaises(ValidationError):
            OpenAICompatibleModel(base_url="http://localhost/v1", model="x",
                                  timeout_seconds=0)
        with self.assertRaises(ValidationError):
            OpenAICompatibleModel(base_url="http://localhost/v1", model="x",
                                  max_tokens=True)


    def test_model_availability_requires_exact_model_id(self):
        payload = {"data": [{"id": "other-model"}, {"id": "local-model"}]}
        with patch("scc_core.model_gateway.urlopen",
                   return_value=FakeHTTPResponse(json.dumps(payload).encode())) as mocked:
            self.model.check_model_available()
        request = mocked.call_args.args[0]
        self.assertEqual(request.full_url, "http://127.0.0.1:8080/v1/models")
        self.assertEqual(request.get_method(), "GET")

    def test_model_availability_rejects_missing_model(self):
        payload = {"data": [{"id": "different-model"}]}
        with patch("scc_core.model_gateway.urlopen",
                   return_value=FakeHTTPResponse(json.dumps(payload).encode())):
            with self.assertRaisesRegex(ModelGatewayError, "not available"):
                self.model.check_model_available()

    def test_model_availability_reports_provider_http_errors(self):
        from urllib.error import HTTPError
        error = HTTPError("http://localhost/v1/models", 503, "unavailable", {}, None)
        with patch("scc_core.model_gateway.urlopen", side_effect=error):
            with self.assertRaisesRegex(ModelGatewayError, "HTTP 503"):
                self.model.check_model_available()


if __name__ == "__main__":
    unittest.main()
