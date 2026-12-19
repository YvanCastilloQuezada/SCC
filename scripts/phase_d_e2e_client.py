#!/usr/bin/env python3
from __future__ import annotations
import json, os, sys, time, urllib.error, urllib.request
from datetime import datetime, timedelta, timezone
from scc_core.execution_governance import ExecutionGovernanceStore
from scc_core.budget_ledger import BudgetLedger
from opc_agents.opportunity_digest import opportunity_request_digest

SCC_URL = os.environ["SCC_URL"]
SCC_BEARER = os.environ["SCC_BEARER_TOKEN"]
CAYU_URL = os.environ["CAYU_URL"]

def http(method, url, body=None, bearer=None, timeout=15):
    data = None if body is None else json.dumps(body).encode("utf-8")
    headers = {"Accept": "application/json"}
    if body is not None: headers["Content-Type"] = "application/json"
    if bearer is not None: headers["Authorization"] = f"Bearer {bearer}"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            return resp.status, json.loads(raw.decode("utf-8")) if raw else None
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try: parsed = json.loads(raw.decode("utf-8"))
        except: parsed = raw.decode("utf-8", errors="replace")
        return exc.code, parsed

def main():
    status, project = http("POST", f"{SCC_URL}/v1/projects", {"name": "PhaseD_E2E", "description": "Test"}, bearer=SCC_BEARER)
    assert status == 201, f"project: {status} {project}"
    pid = project["project_id"]; print(f"✅ proyecto: {pid}")

    status, task = http("POST", f"{SCC_URL}/v1/tasks", {"project_id": pid, "title": "OPC eval", "priority": 50}, bearer=SCC_BEARER)
    assert status == 201, f"task: {status} {task}"
    tid = task["task_id"]; print(f"✅ task: {tid}")

    status, obj = http("POST", f"{SCC_URL}/v1/objectives", {"project_id": pid, "title": "Eval", "description": "Test"}, bearer=SCC_BEARER)
    assert status == 201, f"obj: {status} {obj}"
    oid = obj["objective_id"]; print(f"✅ objective: {oid}")

    status, plan = http("POST", f"{SCC_URL}/v1/objectives/{oid}/plans", {"tasks": [{"task_id": tid, "priority": 50, "depends_on": []}]}, bearer=SCC_BEARER)
    assert status == 201, f"plan: {status} {plan}"
    plid = plan["plan_id"]; print(f"✅ plan: {plid}")

    status, _ = http("POST", f"{SCC_URL}/v1/plan-revisions/{plid}/publish", {}, bearer=SCC_BEARER)
    assert status == 200, f"publish: {status}"
    print("✅ plan published")

    req_id = f"req-{int(time.time())}"
    idea = "Evaluar SaaS de inventario para PYMEs en Perú con facturación electrónica."
    digest_payload = {"project_id": pid, "plan_id": plid, "scc_task_id": tid, "request_id": req_id, "idea": idea, "context": {"sector": "software"}}
    rd = opportunity_request_digest(digest_payload)
    
    db_path = os.environ.get("SCC_DB_PATH", "/tmp/scc-phase-d/scc.sqlite3")
    gov = ExecutionGovernanceStore(db_path)
    auth = gov.authorize(project_id=pid, plan_id=plid, task_id=tid, principal_id="local-tester", decision="ALLOW", policy_version="v1", limits={"max_tokens": 100000, "max_concurrency": 1}, expires_at=(datetime.now(timezone.utc) + timedelta(hours=2)).isoformat(), request_digest=rd)
    print(f"✅ authorization: {auth.authorization_id}")

    intent, created = gov.create_intent(auth.authorization_id, idempotency_key=f"e2e-{int(time.time())}", request_digest=rd)
    print(f"✅ intent: {intent.intent_id} (created={created})")

    # CRITICAL FIX: Budget Reserve
    budget = BudgetLedger(db_path)
    res, res_created = budget.reserve(intent.intent_id, reserved_tokens=100000)
    print(f"✅ budget reserved: {res.reservation_id} (created={res_created}, tokens={res.reserved_tokens})")

    payload = {"project_id": pid, "plan_id": plid, "scc_task_id": tid, "request_id": req_id, "authorization_ref": auth.authorization_id, "request_digest": rd, "idea": idea, "context": {"sector": "software"}}
    status, dispatch = http("POST", f"{SCC_URL}/v1/execution-dispatch-intents/{intent.intent_id}/dispatch", payload, bearer=SCC_BEARER, timeout=60)
    print(f"✅ dispatch status={status} body={dispatch}")
    assert status == 202, f"dispatch: {status} {dispatch}"
    cayu_tid = dispatch["task_id"]

    for _ in range(60):
        status, doc = http("GET", f"{SCC_URL}/v1/execution-dispatch-intents/{intent.intent_id}", bearer=SCC_BEARER)
        if status == 200 and doc.get("state") == "SUBMITTED":
            print(f"✅ intent SUBMITTED: runtime={doc.get('runtime_execution_id')}")
            break
        time.sleep(1)

    print(f"⏳ Polling CAYU task {cayu_tid}...")
    for _ in range(180): # 15 min
        status, doc = http("GET", f"{CAYU_URL}/debug/tasks/{cayu_tid}")
        if status == 200:
            st = str(doc.get("status", "")).lower()
            if st not in ("pending", "claimed"):
                print(f"  ➔ task status={st}")
            if st in ("completed", "failed", "cancelled", "error"):
                print("\nFINAL CAYU TASK:")
                print(json.dumps(doc, indent=2, default=str))
                if st == "completed":
                    print("✅ RESULT:", json.dumps(doc.get("result", {}), indent=2, default=str)[:2000])
                    return 0
                else:
                    print("❌ ERROR:", doc.get("error"))
                    return 1
        time.sleep(5)
    
    print("⚠️ Timeout esperando task.")
    return 1

if __name__ == "__main__":
    sys.exit(main())
