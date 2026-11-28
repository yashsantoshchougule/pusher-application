# PUS-01 — Standalone window and reference application shell are missing

Must Fix. [Master](MASTER.md). The authenticated app currently uses a dark workspace with a small header and lacks a web manifest. Add the warm console as the workspace default, preserve the prescribed five-color palette as the selectable dark mode, and keep routes app-only. Match the plum sidebar, peach current view, account navigation and shared Guard/run indicators. Default account label comes from the actual session. Show pending and live states from existing APIs.

Implement by updating Workspace, shared CSS, and app metadata. Publish local 192/512 icons and a standalone manifest through Vite and Caddy. Keep API traffic network-only. Add an optional Windows launcher mode with a separate browser profile inside the project and wait for the same-origin frontend and API before opening the window.

Verify with Vite build, manifest and icon route checks, and a native visible browser window. Revert these files together to roll back. No database migration.

[MDN installability](https://developer.mozilla.org/en-US/docs/Web/Progressive_web_apps/Guides/Making_PWAs_installable)
