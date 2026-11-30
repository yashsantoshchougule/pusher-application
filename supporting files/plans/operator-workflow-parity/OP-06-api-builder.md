# OP-06 — API Builder

Priority 6 in the [operator audit](source-audit.txt).

## Reference and baseline

The sibling ApiBuilderView puts the numbered step, editable name, method, and reorder controls in the same header. Dry-run results appear above the steps with elapsed time, pass count, extracted variable names, and status, latency and error per step. The app's endpoint already returns safe per-step metadata, but the UI hides HTTP status and latency on failure and does not use the sanitized saved log.

## Execution prompt

1. Match the compact numbered editor and top-of-builder diagnostic layout while keeping all available methods, field validation, native labels, and accessible reorder actions. Clarify that a single dry run uses the verified target and write steps may change data.
2. Display the chain verdict, cancellation, elapsed time, executed pass count, extracted variable names, and sanitized per-step status, latency and errors. Use the saved run summary after returning to the view. Never render extracted values or persist raw headers, bodies or query data. Keep draft-mode versus saved semantics.
3. Reuse the existing dry-run API and add only wall-clock duration measured by the server. Verify one successful sandbox chain and one failing expected-status assertion with a real HTTP status and elapsed time. Confirm credentials stay out of the stored response, and run the frontend build and smoke check.

Rollback requires a source revert. New API fields are additive.
