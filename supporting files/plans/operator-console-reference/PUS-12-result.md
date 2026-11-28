# PUS-12 — Verify Target controls and status styling differ from the requested screen

[Master](MASTER.md) · [Plan](PUS-12-target-screen.md).

The Verify Target route follows the second and third images for the status strip, notice, field and checkbox placement, Guard steps, and right-hand cards. DNS previews are debounced and cancellable. Project-name edits save on Enter or blur. The UI uses the returned DNS code and the saved Guard ID, quota, and timer.

Chrome opened an isolated SQLite preview. Editing the name saved on blur and persisted across reload. Local verification enabled the 48-hour countdown. Switching to external mode preserved the address and showed the backend rejection for the preview port. Revoking the disposable Guard through the local API showed its saved ID and locked 00:00:00 timer after reload. The Edge Diagnostics link opened the guide for an unverified target.

The full Python suite passed 57 tests, including a regression assertion that an automatic preview does not revoke an active Guard. Seven frontend tests, the local console smoke, the production build and bundle-size check, and document integrity checks passed.

Result — Resolved in the application.
