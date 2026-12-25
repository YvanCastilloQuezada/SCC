from types import SimpleNamespace

from scc_core.reconciliation_runner import SCCOpportunityReconciliationRunner


class FakeGovernance:
    def __init__(self, intents):
        self.intents = intents

    def list_reconciliation_candidate_ids(self, *, limit):
        return tuple(self.intents)[:limit]

    def get_intent(self, intent_id):
        return self.intents[intent_id]


class FakeAdapter:
    def __init__(self, outcomes=None, failures=None):
        self.outcomes = outcomes or {}
        self.failures = failures or {}
        self.calls = []

    def reconcile(self, intent_id):
        self.calls.append(intent_id)
        if intent_id in self.failures:
            raise self.failures[intent_id]
        return SimpleNamespace(outcome=self.outcomes.get(intent_id, "DEFERRED"))


def test_runner_reconciles_only_submitted_cayu_intents_and_skips_submission_recovery():
    intents = {
        "ready": SimpleNamespace(state="SUBMITTED", runtime_name="cayu", runtime_execution_id="task-1"),
        "unknown_without_identity": SimpleNamespace(state="UNKNOWN", runtime_name=None, runtime_execution_id=None),
        "submission_started": SimpleNamespace(state="SUBMISSION_STARTED", runtime_name=None, runtime_execution_id=None),
        "other_runtime": SimpleNamespace(state="SUBMITTED", runtime_name="other", runtime_execution_id="task-2"),
    }
    adapter = FakeAdapter({"ready": "RECONCILED"})
    runner = SCCOpportunityReconciliationRunner(
        governance=FakeGovernance(intents), adapter=adapter, batch_size=10,
    )

    result = runner.run_once()

    assert adapter.calls == ["ready"]
    assert result.scanned == 4
    assert result.attempted == 1
    assert result.reconciled == 1
    assert result.skipped == 3
    assert result.failed == 0


def test_runner_isolates_one_failed_intent_and_continues_batch():
    intents = {
        "broken": SimpleNamespace(state="SUBMITTED", runtime_name="cayu", runtime_execution_id="task-1"),
        "next": SimpleNamespace(state="SUBMITTED", runtime_name="cayu", runtime_execution_id="task-2"),
    }
    adapter = FakeAdapter(
        {"next": "DEFERRED"},
        {"broken": RuntimeError("readback unavailable")},
    )
    runner = SCCOpportunityReconciliationRunner(
        governance=FakeGovernance(intents), adapter=adapter,
    )

    result = runner.run_once()

    assert adapter.calls == ["broken", "next"]
    assert result.attempted == 2
    assert result.failed == 1
    assert result.deferred == 1


def test_runner_bounds_batch_size_and_candidate_query():
    intents = {
        str(index): SimpleNamespace(state="SUBMITTED", runtime_name="cayu", runtime_execution_id=f"task-{index}")
        for index in range(5)
    }
    adapter = FakeAdapter()
    runner = SCCOpportunityReconciliationRunner(
        governance=FakeGovernance(intents), adapter=adapter, batch_size=2,
    )

    result = runner.run_once()

    assert result.scanned == 2
    assert result.attempted == 2
    assert len(adapter.calls) == 2
