# SEC-2B-02 — Post-Run Cache Drops Chart Timeline (`run_manager.py:67`)

**Priority:** Must Fix (#2 in [Master Report](./00-master-report.md))  
**Governing Rules & Specs:** [`05_telemetry_crash_diagnosis_reports_and_pdf.md`](../../pusher%20features%20and%20details/05_telemetry_crash_diagnosis_reports_and_pdf.md), [`00-master-report.md`](./00-master-report.md)

---

## 1. Problem, Visible Impact & Root Cause

1. **Completed Run Cache Strips `timeline_points` (`backend/core/run_manager.py:67`):**
   - When a `LoadEngine` finishes (`engine.status == "COMPLETED"`), `RunManager.release_owner` caches a post-run snapshot in `self._recent[owner_id]` for `120s`.
   - `frontend/src/lib/runMonitor.js` requests `/api/load/status?include_timeline=true` on initial dashboard load or after a WebSocket close/reconnect (`needsTimeline = true`), and `/api/load/ws` sends an initial snapshot from `run_manager.recent_telemetry(actor.user_id)`.
   - **Root Cause:** `RunManager.release_owner` called `engine.snapshot()` with the default `include_timeline=False`, omitting `"timeline_points"` from `self._recent[owner_id]`.
   - **Visible Impact:** Polling recovery or WebSocket reconnects within `120s` after a run finishes receive a terminal `COMPLETED` snapshot with no `timeline_points`, leaving `ProjectHealthChart` empty until the saved report is opened manually.

---

## 2. Expected Behavior & Acceptance Criteria

1. `RunManager.release_owner` caches `engine.snapshot(include_timeline=True)` so the bounded `timeline_points` array (`[-120:]`) stays available throughout the 120s post-run recovery window.
2. `RunManager.recent_telemetry(owner_id, *, include_timeline: bool = True)` preserves `timeline_points` by default (used by WS reconnect `SNAPSHOT` and recovery), and when `include_timeline=False` is passed from lightweight polling (`/api/load/status` without `include_timeline=true`), returns the compact snapshot without `timeline_points`.
3. `load_router.get_load_status` forwards `include_timeline=include_timeline` to `run_manager.recent_telemetry(...)`.
4. Tests verify that after `release_owner`:
   - `recent_telemetry(owner)` and `GET /api/load/status?include_timeline=true` include `timeline_points`.
   - `GET /api/load/status` (`include_timeline=false`) omits `timeline_points` without mutating or evicting the cached full snapshot.
   - WS `/api/load/ws` post-completion snapshot includes `timeline_points`.

---

## 3. Detailed Implementation Prompt & Ordered Steps

1. Update [`backend/core/run_manager.py`](../../../backend/core/run_manager.py):
   - Change `engine.snapshot()` in `release_owner` (`#L67`) to `engine.snapshot(include_timeline=True)`.
   - Update `recent_telemetry(self, owner_id: str, *, include_timeline: bool = True)` so `include_timeline=False` returns a shallow dict excluding `"timeline_points"` while keeping the full cached snapshot intact.
2. Update [`backend/api/load_router.py`](../../../backend/api/load_router.py) (`get_load_status`, `#L269`) to pass `include_timeline=include_timeline` to `run_manager.recent_telemetry(...)`.
3. Add post-run cache & status/WS timeline preservation tests in [`supporting files/testing/unit/test_part4_load_engine_and_breakers.py`](../../testing/unit/test_part4_load_engine_and_breakers.py).
4. Run `verify_docs_integrity.py` and `pytest` (`test_part4_load_engine_and_breakers.py`), then save verification output in `SEC-2B-02-result.md` and update [`00-master-report.md`](./00-master-report.md).
