# OP-07 — Test History

Priority 7 in the [operator audit](source-audit.txt).

## Reference and baseline

The sibling table keeps its headings visible in empty states and offers quick compare, graph, report, PDF and clone controls. Its graph area sits below the table. The supplied audit explicitly asks to attach it to the selected row. The app currently renders the full report after the table and disables account-wide archive whenever the active filters return no rows.

## Execution prompt

1. Keep an accessible table shell with distinct loading, no history, and no matching results states and compact local timestamps with the full date and time available. Insert a detail row directly after the expanded record with graph, failure diagnosis, and links to report and PDF.
2. Keep filtered pagination, selected runs, comparison order, export, and quota-aware clone. Preserve soft archiving and its confirmation. Once the operator's account has a known run, a zero-match filter must not hide the account-wide archive action. Do not add an unfiltered request for every filter interaction.
3. Verify row expansion, collapse, filtering, comparison, and that existing owner-scoped report and archive tests pass. Keep the detail row bounded in desktop and narrow layouts. Do not perform deletion against user data.

The API remains compatible. Source rollback restores the previous table behavior.
