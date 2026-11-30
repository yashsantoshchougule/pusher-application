# RP-01 — Sign-in, sign-up, and recovery

## Implementation prompt

Use the sibling website `LoginPage.jsx` and `AccountRecoveryPage.jsx` to match the entry and recovery flow. The application currently initializes Log In, loads a single artwork asset, and navigates away as soon as password replacement succeeds.

1. In `AuthPage.jsx`, initialize Sign Up for the bare entry route and honor `?view=login` for known returning-user links. Keep the existing account mode controls, names, terms, OAuth, offline access, and MFA.
2. In `AuthFrame.jsx`, load one optimized local frame from the 100-frame sequence using the website’s four time ranges. Recheck once a minute and clean up on unmount. Use the current still as an image error fallback.
3. In `AccountPage.jsx`, display a success status and a direct Log In link after the recovery-only session is closed. Keep the invalid-link and password mismatch states, and discard the in-memory client by navigation if cleanup fails.
4. Verify default and explicit Log In selection, frame boundaries including midnight, complete asset coverage, and success/error paths with local fixtures. Run Node tests and the Vite build. Hosted provider callbacks and email delivery require access to a test account.

The change has no database migration. Rollback is limited to the auth views, the local artwork, and their tests.
