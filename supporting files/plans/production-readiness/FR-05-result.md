# FR-05 — Hosted previews

**Status:** Blocked on the staging host and a preview hosting target with isolated Auth and application data.

The current pull-request workflow already runs backend tests, frontend checks, and container builds. Once staging hosting is available, exercise one review change through an isolated preview URL, exact Auth callbacks, and automatic cleanup on review closure. Keep deployment credentials scoped to reviewed changes and temporary preview resources.
