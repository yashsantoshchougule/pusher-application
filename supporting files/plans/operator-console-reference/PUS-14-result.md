# PUS-14 — API Builder empty state and action placement differ from the reference

[Master](MASTER.md) · [Plan](PUS-14-builder-layout.md).

The API Builder now uses the reference heading, compact mode toolbar, full-width dashed Add Step control, empty-state guidance, and two equal-width save actions. Step editors stay inside the builder card. Options wrap on narrow viewports. The mode label reflects the saved journey and target verification controls whether requests can run.

The Chrome preview matched the empty layout. Adding a step enabled saving while Dry Run and Launch remained disabled. The step saved, remained present after navigation, and passed a one-request dry run against the verified built-in sandbox. Enabling and saving the journey updated the mode badge and enabled Launch.

The production build and bundle check, backend and frontend suites, local console smoke, and document integrity checks passed.

Result — Resolved in the application.
