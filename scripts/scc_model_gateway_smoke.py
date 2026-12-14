"""Live, read-only smoke test for SCC's configured OpenAI-compatible model.

Run from the repository root with:
    PYTHONPATH=src .venv-scc/bin/python scripts/scc_model_gateway_smoke.py

This checks the exact model in GET /models, then sends one plain user message
with no tool definitions. It does not construct SCC services, access project
data, persist messages, or invoke Cayu.
"""
from __future__ import annotations

from scc_core.copilot import CopilotMessage
from scc_core.errors import ValidationError
from scc_core.model_gateway import ModelGatewayError
from scc_core.model_gateway_config import ModelGatewayConfig


def main() -> int:
    try:
        config = ModelGatewayConfig.from_env()
        model = config.build_model()

        print("SCC MODEL GATEWAY PREFLIGHT")
        print(f"API_BASE={config.base_url}")
        print(f"MODEL_ID={config.model}")
        print("STEP_1_CATALOG=checking")
        model.check_model_available()
        print("STEP_1_CATALOG=PASS")

        print("STEP_2_INFERENCE=checking")
        turn = model.complete(
            messages=(
                CopilotMessage(
                    role="user",
                    content="Reply with exactly this token and nothing else: SCC_RUNTIME_OK",
                ),
            ),
            tools=(),
        )
        if turn.tool_calls:
            print("STEP_2_INFERENCE=FAIL")
            print("ERROR=provider returned tool calls although no tools were supplied")
            return 2
        content = (turn.content or "").strip()
        if not content:
            print("STEP_2_INFERENCE=FAIL")
            print("ERROR=provider returned an empty assistant response")
            return 2
        print("STEP_2_INFERENCE=PASS")
        print("MODEL_RESPONSE_BEGIN")
        print(content[:2000])
        print("MODEL_RESPONSE_END")
        print("OVERALL=PASS")
        return 0
    except (ValidationError, ModelGatewayError) as exc:
        print("OVERALL=FAIL")
        print(f"ERROR={type(exc).__name__}: {exc}")
        return 2
    except Exception as exc:
        print("OVERALL=FAIL")
        print(f"ERROR=unexpected {type(exc).__name__}")
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
