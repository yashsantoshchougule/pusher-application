# OP-02 — Workspace shell

Priority 2 in the [operator audit](source-audit.txt).

## Reference and baseline

Study the sibling DashboardPage header, 224 px navigation, status area and WafSetupPage. The app already matches the seven-section order and main dimensions. It also provides focus handling, hash links, saved appearance and metric preferences, standalone metadata, and live connection status. The principal missing workflow is the dedicated guide, currently a two-paragraph modal.

## Execution prompt

1. Match the reference icon choices, header controls, navigation state, and width at the app's desktop and mobile breakpoints. Keep current-page semantics, the skip link, the profile link, and live connection state.
2. Add the reference's WAF setup and edge diagnostics guide as a lazy authenticated workspace subview. Keep the seven primary links and the existing public app routes. Include back navigation, verified status and Guard expiry, the one-request reachability diagnostic for the current verified target, and result status/time/provider/recommendation. Reuse the existing restricted API, never issue a probe on navigation, and keep the operator's target security checks in the backend.
3. Verify opening and closing the menu, link highlighting, guide and return controls, and unavailable states. Confirm the modal is replaced by the authenticated workspace path. Run the production build and retain the preview evidence.

Rollback only changes workspace source. No API or database migration is required.
