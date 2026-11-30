# OP-04 — Verify Target

Priority 4 in the [operator audit](source-audit.txt).

## Reference and baseline

The sibling VerifyTargetView opens with an empty target, a device lock in the quota ribbon, an explicit sandbox toggle, and the three Guard stages. The app auto-populates the built-in sandbox when offline. The browser can switch modes and verify but the toggle currently retains the sandbox address when starting without an external draft. Diagnostics can also run immediately from a compact result, duplicating the new guide.

## Execution prompt

1. Start a fresh operator workspace with an empty external target. Let the operator explicitly select the built-in local sandbox and preserve an external draft when toggling. Hydrate a previously saved sandbox or external target from the existing session state.
2. Keep the quota, device binding, revocation audit, 48-hour clock, guarded URL and DNS feedback, download and checksum, and clear install and verify steps. Align visible empty and locked cues with the sibling and show the full device reference without crowding small screens.
3. Point the target card to the authenticated WAF guide. Restrict its probe to the currently verified target. Keep server-side Guard checks, rate limits, production sandbox restrictions, and destination policy intact.
4. Verify fresh empty state, the local sandbox toggle and verified status, and the guide's one-shot sandbox outcome. Run target tests and the build. Hosted Guard install, device and provider behavior require a controlled staging target.

No migration is needed. Rollback changes the UI entry state and link only.
