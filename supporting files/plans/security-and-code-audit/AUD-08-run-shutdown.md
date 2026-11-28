# AUD-08 Run shutdown and admission can release capacity early

**Priority:** Must fix, eighth in [the master audit](00-master-audit.md).

## Implementation prompt

1. Keep one owner reservation for the full worker lifetime, including startup failures and the `STOPPING` state.
2. Unify normal completion, failure, cancellation, and emergency stop around one finalization task. Stop embedded tasks and signal, terminate when needed, and reap child processes off the event loop.
3. Let emergency stop report worker shutdown independently from report persistence. Preserve capacity until cleanup and return a pending status when shutdown is still in progress.
4. Stop all active runs during app shutdown before closing the database pool. Test replacement admission, stalled persistence, and process teardown with bounded local fixtures, then run existing stop tests.
