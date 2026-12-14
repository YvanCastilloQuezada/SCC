# Cayu Reconciliation Worker

## Operating model

CayuReconciliationWorker is a bounded, explicitly invoked batch primitive.
It is not a daemon, scheduler, polling loop, or automatic retry mechanism.
The caller supplies a finite iterable of SCC dispatch intent IDs selected by
an authorized control plane.

## Safety limits

- Sequential processing only; no hidden parallelism.
- Configurable batch size from 1 to 100; default 20.
- Input iteration is capped at max_batch_size + 1 before rejection, so an
  accidental infinite iterable cannot cause unbounded materialization.
- Per-intent reconciliation lease is bounded from 1 to 3600 seconds.
- Blank and duplicate intent IDs are rejected before any runtime call.
- Domain failures are recorded as FAILED item results and the batch continues.
- Unexpected programming errors propagate; they are not silently converted
  into ordinary item failures.
- Each item delegates to CayuReconciliationAdapter, which never submits work
  and preserves UNKNOWN budget reservations without sufficient verified usage.

## Deliberate omissions

There is no candidate-discovery query, background scheduler, periodic polling,
parallel execution, process supervisor, or automatic lease renewal. Those
features require separate policy, authorization, operational telemetry, and
recovery design. The worker does not make itself autonomous.

## Invocation contract

The caller must provide an explicitly selected list/iterable of intent IDs
and a stable worker identity. The batch result reports processed, reconciled,
deferred, and failed counts with per-intent outcomes.
