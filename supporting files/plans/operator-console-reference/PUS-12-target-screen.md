# PUS-12 — Verify Target controls and status styling differ from the requested screen

[Master](MASTER.md).

Use the second and third images for the compact quota and device strip, revocation banner, two-column verification layout, full-width inputs, DNS strip, right-aligned sandbox checkbox, and full-width Guard actions. Match the idle, invalid, active, and revoked presentation using the current account and backend response.

Preview URL and DNS validation after a short debounce. The preview uses the existing admission limit and DNS validation, with a hostname fallback for the project name. It skips the verified metadata probe, which can have Guard lifecycle side effects. Preserve explicit ownership verification, optional metadata detection after verification, and confirmed permanent revocation. Apply UI changes within Verify Target and verify the local sandbox, external-mode DNS rejection, and persisted revocation in an isolated Chrome preview.
