# RP-07 result

Resolved locally. History and the single-run report display first endpoint failure, timing and load, observed average and P95, severity, bounded error counts, and plain-language causes from the same owner-scoped API. Newly observed 4xx and 5xx statuses are preserved where available. The API fixture verifies a healthy endpoint, a failure at second zero, a sparse legacy row, and redaction of a query and an unknown code. All 24 focused Python tests and the Vite build passed.
