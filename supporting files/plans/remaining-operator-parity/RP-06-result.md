# RP-06 result

Resolved locally. Worker batches carry the observed time and last HTTP status. The shared metrics table is used by Dashboard and Reports. An out-of-order batch and timeout fixture confirms older or missing HTTP results do not overwrite the newest response. The initial fixture omitted the IPC event type and exercised no aggregation. Correcting the fixture produced a clean rerun of 23 engine/report tests. The Vite build and offline three-step console smoke passed, including each step’s final HTTP status.
