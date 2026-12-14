"""OpenAI Chat Completions-compatible model gateway.

Uses only the Python standard library. Suitable for local llama.cpp servers
and compatible hosted endpoints. It does not execute tools; SCC does that.
"""
from __future__ import annotations

import json
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from .copilot import CopilotMessage, CopilotToolCall, ModelTurn
from .errors import ValidationError

_MAX_RESPONSE_BYTES = 1_048_576
_MAX_REQUEST_BYTES = 2_097_152


class ModelGatewayError(RuntimeError):
    """A provider request failed or returned an invalid response."""


class OpenAICompatibleModel:
    """Synchronous OpenAI-compatible /v1/chat/completions adapter.

    base_url is the API root, e.g. http://127.0.0.1:8080/v1.
    api_key is optional for local runtimes. No key is stored or logged.
    """

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key: str | None = None,
        timeout_seconds: float = 60.0,
        max_tokens: int = 2048,
    ) -> None:
        if not isinstance(base_url, str) or not base_url.strip():
            raise ValidationError("base_url is required")
        parsed = urlsplit(base_url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValidationError("base_url must be an absolute HTTP(S) URL")
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValidationError("base_url cannot contain credentials, query, or fragment")
        if not isinstance(model, str) or not model.strip() or len(model) > 256:
            raise ValidationError("model must be a non-empty string of at most 256 characters")
        if api_key is not None and (not isinstance(api_key, str) or not api_key.strip()):
            raise ValidationError("api_key must be None or a non-empty string")
        if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float)):
            raise ValidationError("timeout_seconds must be numeric")
        if not 0.1 <= timeout_seconds <= 300:
            raise ValidationError("timeout_seconds must be between 0.1 and 300")
        if isinstance(max_tokens, bool) or not isinstance(max_tokens, int) or not 1 <= max_tokens <= 32768:
            raise ValidationError("max_tokens must be an integer between 1 and 32768")
        api_root = base_url.rstrip("/")
        self._endpoint = api_root + "/chat/completions"
        self._models_endpoint = api_root + "/models"
        self._model = model.strip()
        self._api_key = api_key
        self._timeout = float(timeout_seconds)
        self._max_tokens = max_tokens

    def check_model_available(self) -> None:
        """Verify provider connectivity and exact model availability via GET /models."""
        endpoint = self._models_endpoint
        headers = {"Accept": "application/json"}
        if self._api_key:
            headers["Authorization"] = "Bearer " + self._api_key
        request = Request(endpoint, headers=headers, method="GET")
        try:
            with urlopen(request, timeout=self._timeout) as response:
                raw = response.read(_MAX_RESPONSE_BYTES + 1)
        except HTTPError as exc:
            raise ModelGatewayError(f"model provider returned HTTP {exc.code} during model check") from None
        except (URLError, TimeoutError, OSError) as exc:
            raise ModelGatewayError(
                f"model provider connectivity check failed: {type(exc).__name__}"
            ) from None
        if len(raw) > _MAX_RESPONSE_BYTES:
            raise ModelGatewayError("model provider model list exceeds the 1 MiB limit")
        try:
            payload = json.loads(raw.decode("utf-8"))
            models = payload["data"]
            identifiers = {
                item["id"] for item in models
                if isinstance(item, dict) and isinstance(item.get("id"), str)
            }
        except (UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError):
            raise ModelGatewayError("model provider returned an invalid model list") from None
        if self._model not in identifiers:
            raise ModelGatewayError("configured model is not available from the provider")

    def complete(
        self,
        *,
        messages: tuple[CopilotMessage, ...],
        tools: tuple[dict, ...],
    ) -> ModelTurn:
        payload = {
            "model": self._model,
            "messages": [self._message_payload(message) for message in messages],
            "tools": [self._tool_payload(tool) for tool in tools],
            "tool_choice": "auto",
            "max_tokens": self._max_tokens,
            "stream": False,
        }
        try:
            body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"),
                              allow_nan=False).encode("utf-8")
        except (TypeError, ValueError) as exc:
            raise ValidationError("Copilot request is not valid JSON") from exc
        if len(body) > _MAX_REQUEST_BYTES:
            raise ValidationError("model request exceeds the 2 MiB limit")
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self._api_key:
            headers["Authorization"] = "Bearer " + self._api_key
        request = Request(self._endpoint, data=body, headers=headers, method="POST")
        try:
            with urlopen(request, timeout=self._timeout) as response:
                raw = response.read(_MAX_RESPONSE_BYTES + 1)
        except HTTPError as exc:
            raise ModelGatewayError(f"model provider returned HTTP {exc.code}") from None
        except (URLError, TimeoutError, OSError) as exc:
            raise ModelGatewayError(f"model provider request failed: {type(exc).__name__}") from None
        if len(raw) > _MAX_RESPONSE_BYTES:
            raise ModelGatewayError("model provider response exceeds the 1 MiB limit")
        try:
            data = json.loads(raw.decode("utf-8"))
            message = data["choices"][0]["message"]
        except (UnicodeDecodeError, json.JSONDecodeError, KeyError, IndexError, TypeError, AttributeError):
            raise ModelGatewayError("model provider returned an invalid chat completion") from None
        content = message.get("content")
        if content is not None and not isinstance(content, str):
            raise ModelGatewayError("model provider returned non-text content")
        calls = []
        for item in message.get("tool_calls") or []:
            try:
                call_id = item["id"]
                function = item["function"]
                name = function["name"]
                arguments = json.loads(function.get("arguments", "{}"))
            except (KeyError, TypeError, json.JSONDecodeError):
                raise ModelGatewayError("model provider returned an invalid tool call") from None
            if not isinstance(call_id, str) or not call_id or len(call_id) > 128:
                raise ModelGatewayError("model provider returned an invalid tool call ID")
            if not isinstance(name, str) or not name or not isinstance(arguments, dict):
                raise ModelGatewayError("model provider returned invalid tool arguments")
            calls.append(CopilotToolCall(call_id, name, arguments))
        return ModelTurn(content=content, tool_calls=tuple(calls))

    @staticmethod
    def _message_payload(message: CopilotMessage) -> dict:
        if message.role == "tool":
            if not message.tool_call_id or not message.name:
                raise ValidationError("tool messages require tool_call_id and name")
            return {
                "role": "tool",
                "tool_call_id": message.tool_call_id,
                "name": message.name,
                "content": message.content,
            }
        if message.role == "assistant" and message.tool_calls:
            return {
                "role": "assistant",
                "content": message.content or None,
                "tool_calls": [{
                    "id": call.call_id,
                    "type": "function",
                    "function": {
                        "name": call.name,
                        "arguments": json.dumps(call.arguments, ensure_ascii=False,
                                                separators=(",", ":"), allow_nan=False),
                    },
                } for call in message.tool_calls],
            }
        if message.role not in {"system", "user", "assistant"}:
            raise ValidationError("unsupported Copilot message role")
        return {"role": message.role, "content": message.content}

    @staticmethod
    def _tool_payload(tool: dict) -> dict:
        if not isinstance(tool, dict) or not {"name", "description", "parameters"} <= set(tool):
            raise ValidationError("invalid SCC tool specification")
        return {
            "type": "function",
            "function": {
                "name": tool["name"],
                "description": tool["description"],
                "parameters": tool["parameters"],
            },
        }
