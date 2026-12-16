#!/usr/bin/env bash
SCC_ROOT="/home/arki/SCC"
SCAFFOLD="/home/arki/SCC-CAYU-CODING-SCAFFOLD/scc-coding-probe"
PY="$SCAFFOLD/.venv-py314/bin/python"

echo "=== E2E HARDENED ==="
"$PY" -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:11800/v1/models', timeout=3)" 2>/dev/null && echo "PRIMARY_OK" || echo "PRIMARY_DOWN"
"$PY" -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:11801/v1/models', timeout=3)" 2>/dev/null && echo "REVIEWER_OK" || echo "REVIEWER_DOWN"
"$PY" -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:11802/v1/health', timeout=3)" 2>/dev/null && echo "REGISTRY_OK" || echo "REGISTRY_DOWN"

TEST_DIR="/tmp/scc-e2e-hardened-$(date +%s)"
mkdir -p "$TEST_DIR"
cd "$SCAFFOLD"
"$PY" - "$TEST_DIR" <<'PY'
import asyncio, sys, subprocess
from pathlib import Path
from cayu import AgentSpec, CayuApp, Message, RunRequest
from cayu.environments import Environment, EnvironmentSpec
from cayu.runners import LocalRunner
from cayu.tools import ExecCommandTool, ListFilesTool, ReadFileTool, WriteFileTool
from cayu.workspaces import LocalWorkspace
sys.path.insert(0, ".")
from configuration.providers import configured_provider, resolved_agent_model

test_dir = Path(sys.argv[1])

async def main():
    model = resolved_agent_model("primary")
    assert model == "gemma-4-12B-coder", f"modelo inesperado: {model}"
    provider = configured_provider()
    workspace = LocalWorkspace(test_dir, workspace_id="e2e-hardened")
    runner = LocalRunner(test_dir)
    app = CayuApp()
    app.register_provider(provider, default=True)
    app.register_environment(
        Environment(EnvironmentSpec(name="local-dev", metadata={"kind": "local"}), workspace=workspace, runner=runner),
        default=True,
    )
    app.register_agent(
        AgentSpec(name="scc-coding-probe", model=model),
        tools=[WriteFileTool(), ReadFileTool(), ListFilesTool(), ExecCommandTool()],
    )
    req = RunRequest(
        agent_name="scc-coding-probe",
        session_id="e2e-hardened-001",
        environment_name="local-dev",
        max_steps=20,
        messages=[Message.text("user", "Crea calc.py con add(a,b)=a+b y sub(a,b)=a-b. Verifica con exec_command.")],
    )
    async for ev in app.run(req):
        pass
    await app.aclose()

    calc = test_dir / "calc.py"
    assert calc.exists(), "calc.py no existe"
    result = subprocess.run(
        [sys.executable, "-c", f"import sys; sys.path.insert(0, '{test_dir}'); from calc import add, sub; assert add(2,3)==5; assert sub(5,3)==2; print('CALC_OK')"],
        capture_output=True, text=True,
    )
    assert result.returncode == 0, f"calc falló: {result.stderr}"
    print("E2E_HARDENED_OK")

asyncio.run(main())
PY
