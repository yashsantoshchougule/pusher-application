# PUS-11 — Wide layouts and external Guard steps differ from the live reference

[Master](MASTER.md) · [Implementation prompt](PUS-11-live-layout.md).

Chrome showed excess desktop gutters caused by a centered 1,408 px content cap. Removing that cap aligned the dashboard panels with the reference's 32 px inset. External Guard installation and verification now display separately, while local verification remains one step. The report toolbar follows the reference's inline controls and the chart keeps low latency samples readable when far below the configured ceiling.

The Chrome preview opened all seven screens and showed the wide dashboard after the correction. External Guard controls were disabled while the destination was unconfirmed. A disposable loopback run verified the sandbox, staged a 1 VU and 5 second traffic profile, completed, and opened the populated scorecard.

Result — Resolved in the application.
