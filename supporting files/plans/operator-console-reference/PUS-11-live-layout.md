# PUS-11 — Wide layouts and external Guard steps differ from the live reference

[Master](MASTER.md).

Chrome showed an oversized gutter between the navigation rail and the dashboard at a wide viewport. The reference keeps the same inset from the rail at different widths. Remove the console content width cap while keeping the measured 224 px navigation rail, 68 px header and 32 px desktop content inset.

The external target workflow in the live reference presents Guard installation and ownership verification as separate blocks. Present each action, checksum and device binding context with its current state. Keep local sandbox verification as a single block and retain the existing server-side validation policy. Recheck the dashboard edge and target wizard visually in Chrome.

Use the populated scorecard to check the chart scale at normal latency and align the report selector and PDF action with the reference.
