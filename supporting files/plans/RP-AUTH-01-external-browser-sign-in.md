# RP-AUTH-01 — Open Google and GitHub sign-in in the last-used Chrome profile

- **Priority** Must Fix for the requested Windows desktop sign-in flow.
- **Source** The user's RampPilot sign-in request in this chat.
- **Stage** Implemented locally. Live provider acceptance remains open.
- **Location** Local checkout under `supporting files/plans`.

## Expected experience

1. The user clicks **Log in with Google** or **Log in with GitHub** in RampPilot.
2. RampPilot opens the provider in a normal Chrome tab. Chrome selects the profile it considers last used. This refers to Chrome window or profile activity. The account list within that profile is a separate provider screen.
3. Google offers the person a choice of accounts when it has sign-in sessions available. Request the account picker from GitHub as well. A signed-out or restricted account can still need the provider's normal sign-in or verification. Chrome may show its own profile picker if the relevant profile is locked, unavailable, or constrained by browser policy.
4. RampPilot shows that it is waiting for sign-in. After the user finishes in Chrome, the existing app window automatically completes sign-in and opens the workspace or the normal multi-factor challenge. Ask Windows to restore the existing app window where the launcher can identify it reliably, and show a clear **Return to RampPilot** instruction in Chrome for cases where Windows keeps Chrome in front.
5. The user can cancel and try again. Closing the browser tab without a callback leaves the app able to cancel or retry, and an abandoned attempt expires. When Chrome is missing or blocked, use the registered default browser if it can be opened. Show a clear recovery message when browser launch fails.

## Baseline before implementation

- `frontend/src/pages/AuthPage.jsx` calls `supabase.auth.signInWithOAuth` without `skipBrowserRedirect`. `frontend/src/lib/authSignup.js` sends the callback to the initiating origin's root. This navigates the active app window.
- `frontend/scripts/dev-full.mjs` and `desktop/runtime.py` start the app with a RampPilot-specific `--user-data-dir`. Provider sessions in the regular Chrome profile are therefore separate from the current app window.
- The installed Supabase Auth JS version is `2.119.2`. The active client leaves the authentication flow type at the SDK default. The pinned SDK supports requesting an OAuth URL without automatic browser navigation and exchanging a PKCE code. Keep PKCE scoped to the new desktop OAuth helper so email sign-in, confirmation and password recovery keep their current behavior.
- `AuthPage.jsx` currently records pending OAuth consent in the initiating tab. The current tree has a helper and unit tests for writing that consent to Supabase, but no application caller for the persistence helper was found. Wire it into the successful desktop sign-up attempt before publishing the authenticated session to the main app. Bind consent to that attempt and retain the existing consent gate.
- Read-only research and four existing Node tests passed for OAuth options and consent helper behavior, email sign-up, recovery and session preservation. Native profile routing and provider callbacks have yet to be exercised.

## Implementation tasks in order

1. **Add a desktop-only browser launch path.** Determine eligibility through an explicit capability of the Windows loopback app. Cover the existing shortcut and packaged entry point. Open installed Chrome with the HTTPS authorization URL as an argument, allowing normal Chrome startup to select its own profile. Resolve Chrome through a trusted installation or registered application path. Use the operating system's default browser as the fallback. Keep Chrome profile files, email identities, cookies and browsing history outside the implementation. Preserve the hosted browser flow.
2. **Start a short-lived desktop OAuth attempt.** Use an isolated Supabase client in the RampPilot window with `flowType: 'pkce'`, in-memory verifier storage, disabled URL session detection and `skipBrowserRedirect: true`. Preserve the existing minimal scopes. Pass `prompt=select_account` for both providers and verify that the configured Supabase project forwards it. Use a unique random callback nonce and an independent random polling credential. Keep a single bounded in-memory pending attempt for the app and explicitly invalidate it upon cancellation, replacement or timeout.
3. **Relay the callback through the existing loopback server.** Add a narrowly scoped auth API for opening the browser, checking the attempt, cancelling it and handling its callback. Validate the exact loopback host and origin on app-initiated calls. Validate the provider, approved scopes, configured Supabase HTTPS origin and authorization path, the expected callback URL, and PKCE S256 parameters before launching. Use a route such as `http://127.0.0.1:<port>/api/auth/desktop/oauth/callback/<nonce>` with a path-restricted redirect configuration if the existing Supabase project requires it. Confirm the configured service accepts the actual loopback callback. Keep the callback page minimal and free of external assets, scrub its URL promptly, and never put an account token, verifier or polling credential in it. Handle both success query parameters and provider error fragments, reporting only a normalized result. Relay the short-lived code once to the originating app using the polling credential. Expired, mismatched or consumed callbacks must never resolve a new attempt. Keep sensitive values out of endpoint paths logged by middleware, request logs, analytics and persistent storage.
4. **Complete sign-in in the original RampPilot window.** Exchange the code with the initiating PKCE helper. Apply sign-up consent for the chosen account when applicable. Pass only the Supabase session to the existing app client in the original window, then use its normal session validation, operator identity and multi-factor logic. Stop polling and clear the attempt on cancellation, expiry, unmount or failure. Verify a late result can never replace an account established after the attempt was cancelled.
5. **Run the verification gates and record results in this plan.** Use a disposable loopback fixture first. Then exercise the real hosted provider flow from Windows and publicly document only the verified browser behavior.

## Verification and acceptance

| Check | Evidence required |
| --- | --- |
| Chrome profiles | With two Chrome profiles, alternate the last active regular window and check which profile opens the URL. Repeat with Chrome closed, a clean profile and Chrome unavailable. Cover the current shortcut and the packaged launcher when a runnable package is available. |
| Provider sign-in | Google presents its account chooser for available sessions. GitHub receives its own account-picker request and completes its native authorization flow. Verify each with an authorized test account and compare the operator identity in RampPilot with the selected account. |
| App handoff | The original RampPilot window signs in and shows the correct workspace or MFA screen. Verify no second signed-in RampPilot workspace appears in regular Chrome. Test Windows foreground behavior separately from completion of the app session. |
| Failure handling | Exercise deny, close and cancel, timeout, retry, launch failure, malformed or replayed callbacks, mismatched poll credentials, an overlapping attempt, and a disallowed authorization target. A failed attempt cannot create an app session. |
| Existing auth | Email and password, email confirmation, password recovery, social sign-up consent, sign-out, existing scopes and hosted browser sign-in still pass. |

Extend `supporting files/testing/unit/test_console.mjs` for frontend options and state, and add focused backend tests under `supporting files/testing/unit/` for the browser handoff. Use fake browser launchers for automated tests. Run the docs check, Python tests, Node tests and frontend build:

```powershell
& .\.venv\Scripts\python.exe 'supporting files/testing/unit/verify_docs_integrity.py'
& .\.venv\Scripts\python.exe -m pytest -q
node --test 'supporting files/testing/unit/test_console.mjs'
npm --prefix frontend run build
node 'supporting files/testing/verification/check_bundle_size.mjs'
```

## Dependencies and rollback

- Live verification needs normal Chrome and authorized Google and GitHub test accounts. The user signs in through the provider. Check the existing Supabase configuration first and request authorization for any hosted configuration change.
- Scope is Windows desktop OAuth. Keep sensitive Supabase and provider secrets outside the client and test artifacts. No database schema change is planned.
- Rollback is limited to the new desktop capability, launcher handoff, auth API and frontend OAuth helper. Remove only a callback entry added for this feature if rollback requires it.

## Verification record

See the [implementation results and remaining acceptance checks](RP-AUTH-01-result.md).

## Research sources

- [Chromium startup profile selection](https://chromium.googlesource.com/chromium/src/+/refs/heads/main/chrome/browser/ui/startup/startup_browser_creator.cc)
- [Google OpenID Connect parameters](https://developers.google.com/identity/openid-connect/reference)
- [GitHub OAuth authorization and account picker](https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/authorizing-oauth-apps)
- [Supabase PKCE](https://supabase.com/docs/guides/auth/sessions/pkce-flow), [OAuth options](https://supabase.com/docs/reference/javascript/auth-signinwithoauth) and [redirect handling](https://supabase.com/docs/guides/auth/redirect-urls)
- [Supabase Auth provider forwarding implementation](https://github.com/supabase/auth/blob/master/internal/api/external.go)
- [OAuth guidance for native apps](https://www.rfc-editor.org/rfc/rfc8252)
