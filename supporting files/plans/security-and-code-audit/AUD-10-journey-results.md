# AUD-10 Journey execution miscounts failed and interrupted steps

**Priority:** Must fix, tenth in [the master audit](00-master-audit.md).

## Implementation prompt

1. Use one response evaluator for dry runs and workers. An exact expected HTTP status passes the assertion, and a requested JSON extraction passes only when its value is present. Continue feeding raw response status to safety breakers.
2. Count success only after every journey step passes. Use stable failure codes for unexpected status, transport errors, and extraction failures.
3. Require runtime values when a saved journey indicates query, header, or body inputs were withheld from persistence. Require a target query for single-endpoint runs when the armed template calls for one.
4. Cover negative HTTP assertions, failed extraction, required runtime inputs, and incomplete runs with deterministic fixtures.
