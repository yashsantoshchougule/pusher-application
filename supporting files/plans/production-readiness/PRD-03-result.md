# PRD-03 verification

Hourly PostgreSQL maintenance now locks and cleans bounded batches of expired active Guards, old Guard generation logs, archived runs, and terminal DLQ rows. Expired Guards retain their permanent registry entries. Deletion markers are retained pending a verified token-age bound.

The MFA-protected DLQ API and Profile control show bounded entry metadata and retry a single row. Native PostgreSQL verified that concurrent retries write exactly one run without an extra attempt. The local operations tests verified role and MFA checks, output redaction, and webhook trigger and recovery events. Hosted alert delivery is pending a staging collector.
