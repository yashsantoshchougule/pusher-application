# RP-07 — Test History

## Implementation prompt

History already expands the chart and a short endpoint table inside the selected row. Bring the reference diagnosis fields into that panel and expose the same normalized data for Reports and exports. Verify how `worker_process.py` counts failure codes and how `report_service.py` redacts stored parts. Keep older grouped codes readable and record exact 4xx/5xx status codes on new runs when they account for the failure. Present the first failed endpoint, elapsed second and VUs, error counts and percentage, mean and P95 response times, measured health and a plain-language cause. Base classification on observed values and the configured P95 ceiling.

Normalize bounded diagnostic fields in the report API, preserve owner scoping and query redaction, and use a shared React panel in expanded history and report. Verify a healthy row, a failed endpoint at second zero, unavailable legacy metrics, supported error codes, and removal of arbitrary diagnostic text. Rollback by reverting the response additions and shared UI. New code values fit the existing JSON storage.
