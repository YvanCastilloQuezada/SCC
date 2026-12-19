"""Run one fully governed SCC -> CAYU -> dual-GPU opportunity example.

This creates an isolated SCC demo database, publishes a one-task plan, asks
the local operator for an explicit confirmation, dispatches through native
CAYU IPC, waits for the five-agent workflow, verifies the published artifact,
and settles measured token usage. The principal ID is operator-supplied; this
local demo is not an authentication provider and is not production approval UI.
"""
from __future__ import annotations

import argparse
import json
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from scc_core.budget_ledger import BudgetLedger
from scc_core.cayu_native_integration import build_native_cayu_scc_integration
from scc_core.cayu_opportunity_policy import (
    OpportunityEvaluationPolicy,
    build_execution_authorization_verifier,
)
from scc_core.execution_governance import (
    ExecutionGovernanceStore,
    opportunity_request_digest,
)
from scc_core.models import new_id
from scc_core.operation_authority import OperationAuthorityResolver
from scc_core.project_director import ProjectDirectorStore
from scc_core.reconciliation import CayuReconciliationAdapter
from scc_core.store import SQLiteStore
from scc_core.planning import PlannedTask


DEFAULT_IDEA = (
    "Evaluar una OPC unipersonal administrada por SCC y ejecutada por agentes "
    "CAYU: determinar viabilidad estratégica, técnica y financiera, identificar "
    "riesgos adversariales y formular una recomendación sustentada. No autorizar "
    "gastos, contratos, despliegues ni efectos externos."
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--database",
        default=os.environ.get(
            "SCC_DEMO_DATABASE", "./var/scc-cayu-dual-gpu-demo.sqlite3"
        ),
    )
    parser.add_argument(
        "--principal-id",
        default=os.environ.get("SCC_DEMO_PRINCIPAL_ID", ""),
        help="Operator-supplied SCC principal id; this local demo does not authenticate it.",
    )
    parser.add_argument("--max-tokens", type=int, default=50000)
    parser.add_argument("--timeout-seconds", type=int, default=3600)
    parser.add_argument("--poll-seconds", type=float, default=3.0)
    parser.add_argument("--idea", default=DEFAULT_IDEA)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if not args.principal_id.strip():
        raise RuntimeError("Set SCC_DEMO_PRINCIPAL_ID to the operator's SCC principal id.")
    if args.max_tokens <= 0 or args.timeout_seconds <= 0 or args.poll_seconds <= 0:
        raise RuntimeError("Token budget and timeout values must be positive.")

    socket_path = os.environ.get("CAYU_IPC_SOCKET", "").strip()
    if not socket_path:
        raise RuntimeError("CAYU_IPC_SOCKET must point to the running CAYU 0.28.0 IPC socket.")

    database = Path(args.database).expanduser().resolve()
    if database.exists():
        raise RuntimeError(
            f"Demo database already exists: {database}. Choose a new --database path; "
            "the script will not overwrite or reset it."
        )

    store = SQLiteStore(database)
    governance = ExecutionGovernanceStore(database)
    director = ProjectDirectorStore(database)
    budget = BudgetLedger(database)

    project = store.create_project(
        "SCC-CAYU dual-GPU opportunity demonstration",
        "Isolated demonstration project; no external side effects are authorized.",
    )
    task = store.create_task(
        project.project_id,
        "Evaluate the SCC-CAYU dual-GPU OPC opportunity",
        args.idea,
    )
    objective = director.create_objective(
        project.project_id,
        "Produce a verified opportunity dossier",
        "Five-agent review across RTX 3060 and RTX A400.",
    )
    draft = director.create_plan_revision(
        objective.objective_id,
        [PlannedTask(task_id=task.task_id)],
    )
    plan = director.publish_plan_revision(draft.plan_id)

    request_id = new_id("req")
    context = {
        "business_model": "OPC",
        "operating_model": "SCC governs; CAYU executes",
        "inference_targets": {
            "gpu3060": "http://127.0.0.1:11810/v1",
            "gpu_a400": "http://127.0.0.1:11811/v1",
        },
        "constraints": [
            "No external side effects",
            "Human decision remains mandatory",
            "Independent GPU processes; no VRAM aggregation",
        ],
    }
    approval_digest = opportunity_request_digest(
        project_id=project.project_id,
        plan_id=plan.plan_id,
        scc_task_id=task.task_id,
        request_id=request_id,
        idea=args.idea,
        context=context,
    )

    policy = OpportunityEvaluationPolicy(
        max_tokens=args.max_tokens,
        authorization_ref_verifier=build_execution_authorization_verifier(
            governance,
            required_max_tokens=args.max_tokens,
        ),
    )
    integration = build_native_cayu_scc_integration(
        store,
        socket_path=socket_path,
        governance=governance,
        budget=budget,
        director=director,
        policy=policy,
        execution_enabled=True,
        timeout_seconds=30.0,
    )
    health = integration.transport.health()
    print("CAYU IPC:", json.dumps(health, ensure_ascii=False))

    print(json.dumps({
        "project_id": project.project_id,
        "plan_id": plan.plan_id,
        "task_id": task.task_id,
        "principal_id": args.principal_id,
        "reserved_tokens": args.max_tokens,
        "idea": args.idea,
    }, ensure_ascii=False, indent=2))
    confirmation = input(
        "\nSCC creó y publicó el plan. Para autorizar únicamente esta evaluación "
        "de cinco agentes, escribe AUTORIZO: "
    ).strip()
    if confirmation != "AUTORIZO":
        print("No se creó autorización y no se envió ninguna tarea a CAYU.")
        return 0

    approval = governance.authorize(
        project_id=project.project_id,
        plan_id=plan.plan_id,
        task_id=task.task_id,
        principal_id=args.principal_id,
        decision="ALLOW",
        policy_version="scc-human-owner-opportunity-approval-v1",
        limits={
            "max_tokens": args.max_tokens,
            "allowed_actions": ["opportunity.evaluate"],
        },
        expires_at=(datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat(),
        request_digest=approval_digest,
    )
    payload = {
        "project_id": project.project_id,
        "plan_id": plan.plan_id,
        "scc_task_id": task.task_id,
        "request_id": request_id,
        "authorization_ref": approval.authorization_id,
        "idea": args.idea,
        "context": context,
    }

    operation = integration.dispatch.dispatch(
        principal_id=args.principal_id,
        project_id=project.project_id,
        plan_id=plan.plan_id,
        task_id=task.task_id,
        action="opportunity.evaluate",
        payload=payload,
        idempotency_key=f"dual-gpu-demo:{request_id}",
    )
    if not operation.runtime_execution_id:
        raise RuntimeError("SCC dispatch did not persist a CAYU runtime execution id.")

    deadline = time.monotonic() + args.timeout_seconds
    terminal = None
    while time.monotonic() < deadline:
        observed = integration.runtime.inspect(operation.runtime_execution_id)
        status = observed.get("scc_status")
        if status in {"SUCCEEDED", "FAILED", "CANCELLED"}:
            terminal = observed
            break
        print(
            f"CAYU task {operation.runtime_execution_id}: "
            f"{observed.get('status', 'UNKNOWN')}"
        )
        time.sleep(args.poll_seconds)

    if terminal is None:
        raise TimeoutError(
            "CAYU task did not reach a terminal state before the configured timeout. "
            "The durable SCC intent and CAYU task were left intact for inspection."
        )
    if terminal.get("scc_status") != "SUCCEEDED":
        task_error = terminal.get("error")
        raise RuntimeError(
            f"CAYU task ended as {terminal.get('status')}: {task_error or 'no error detail'}"
        )

    intent = integration.dispatch.get_intent_for_operation(operation.operation_id)
    authority = OperationAuthorityResolver(
        store=store,
        governance=governance,
        dispatch=integration.dispatch,
    )
    reconciler = CayuReconciliationAdapter(
        runtime=integration.runtime,
        governance=governance,
        budget=budget,
        evidence_verifier=integration.evidence_verifier,
        authority_resolver=authority.resolve,
    )
    reconciliation = reconciler.reconcile(
        intent.intent_id,
        worker_id="scc-dual-gpu-demo-reconciler",
        lease_seconds=120,
    )

    result = terminal.get("result")
    receipt = result.get("receipt") if isinstance(result, dict) else None
    usage = result.get("usage") if isinstance(result, dict) else None
    summary = {
        "project_id": project.project_id,
        "plan_id": plan.plan_id,
        "scc_task_id": task.task_id,
        "operation_id": operation.operation_id,
        "runtime_execution_id": operation.runtime_execution_id,
        "cayu_status": terminal.get("status"),
        "reconciliation": reconciliation.outcome,
        "actual_tokens": (
            None if reconciliation.reservation is None
            else reconciliation.reservation.actual_tokens
        ),
        "usage_measurement": (
            None if not isinstance(usage, dict)
            else usage.get("measurement_status")
        ),
        "gpu_agent_assignments": {
            "RTX 3060 / Gemma 4 12B": [
                "opc.strategy",
                "sdlc.financial_feasibility",
                "sdlc.committee_moderator",
            ],
            "RTX A400 / Gemma 4 E2B": [
                "sdlc.technical_feasibility",
                "sdlc.red_team",
            ],
        },
        "artifact_id": receipt.get("artifact_id") if isinstance(receipt, dict) else None,
        "dossier_digest_sha256": (
            receipt.get("dossier_digest_sha256") if isinstance(receipt, dict) else None
        ),
        "human_decision_required": True,
        "funding_authorized": False,
        "external_side_effects_allowed": False,
        "database": str(database),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    main()
