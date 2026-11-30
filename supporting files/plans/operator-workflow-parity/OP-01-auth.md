# OP-01 — Sign-in, sign-up, and recovery

Priority 1 in the [operator audit](source-audit.txt).

## Reference and baseline

Read the sibling's `LoginPage.jsx`, `AuthFormPanel.jsx`, `signIn.js`, and `AccountRecoveryPage.jsx`. The reference uses a large split card with landscape artwork, signed-out branding, Log In and Sign Up segments, name fields, a password reveal button, and side-by-side providers. The app's compact card supports offline entry, separate recovery session storage, an MFA challenge, backend session checks, and explicit OAuth terms consent. Keep those functional protections. The reference Remember me widget changes component state only. The app already persists regular Supabase sessions and provides global sign-out.

## Execution prompt

1. Make the auth entry match the reference panel hierarchy and responsive form layout using the app's dark tokens. Use an optimized still from the sibling artwork and one same-origin Vite asset. Keep the app entry on `/`, terms and recovery routes functional, and the local offline banner easy to reach. Use the same visual treatment for compact account forms.
2. Add accessible Log In and Sign Up segments and keyboard-operable show and hide controls. Collect required first and last names on sign-up and send display metadata with the existing email confirmation redirect and terms version. Initialize new operator profiles from bounded display metadata where a profile needs to be created. Never use display metadata for authorization or overwrite a saved operator name.
3. Keep MFA, provider redirects, explicit OAuth consent, email confirmation, and the guarded recovery session intact. Match the reference checking, invalid-link and reset feedback states. Keep the form private and accessible with field autocomplete, focus indicators, alerts, and clear disabled controls.
4. Check sign-in, sign-up fields, consent, reveal controls, and responsive photo placement in the browser using loopback. Test sign-up payload and profile initialization. Run Node checks and the production build. Record live provider and reset delivery checks separately if staging is unavailable.

The existing Auth routes, profile table, and callback contract are sufficient. Rollback is a source revert with no database migration.
