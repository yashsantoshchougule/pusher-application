# RP-AUTH-01 — Open Google and GitHub sign-in in the last-used Chrome profile

- **Priority** Must Fix
- **Status** Implemented locally and verified with synthetic data. Live acceptance is pending.

## Issue and implementation

The previous launcher opened the provider inside RampPilot’s browser profile. Sessions in regular Chrome were separate, so the provider could ask the user to sign in again.

Both Windows launch paths now enable the local browser handoff. The local service opens regular Chrome, validates the provider callback and relays a one-time code to the original RampPilot window. The app exchanges that code, records sign-up consent when applicable, and uses its existing session and multi-factor verification. The full design and acceptance criteria are in the [implementation plan](RP-AUTH-01-external-browser-sign-in.md).

## Checks run

| Check | Result |
| --- | --- |
| `python -m pytest -q` | 141 passed and one skipped. The full run had access to the Windows TCP table. The default sandbox’s TCP-table check failed because Windows denied that access. |
| `node --test 'supporting files/testing/unit/test_console.mjs'` | 29 passed, including provider options, session import, order of consent and cancellation. |
| `npm --prefix frontend run build` and `node 'supporting files/testing/verification/check_bundle_size.mjs'` | Passed. Largest JavaScript output was 230.49 kB. |
| `python 'supporting files/testing/unit/verify_docs_integrity.py'` and `git diff --check` | Passed. |
| Windows browser callback | The local fixture delivered both a synthetic success and provider denial. The browser showed the right message for each outcome and removed the callback parameters from its address bar. |
| Installed SDK and Windows startup | The pinned SDK generated S256 requests with per-attempt flow IDs for both providers. A Windows startup check enabled the browser handoff at the expected loopback origin. |
| Packaged Windows runtime | The release builder staged a disposable payload with the bundled Python, locked dependencies and desktop UI. The bundled runtime served the UI and advertised external-browser sign-in. It served the callback page and rejected a status request without a current sign-in attempt. This check ran from a temporary release directory. |
| Successful sign-in handoff | A disposable loopback service ran the real start, callback and status routes. For both provider choices, the real frontend callback handler and pinned Supabase SDK exchanged a synthetic code, matched its verifier to the original challenge, and signed the correct test identity into the original app client. The fixture supplied the provider responses and did not use a browser profile or real credentials. |
| Last-used Chrome profile | With two disposable Windows Chrome profiles, the launcher opened the URL in the expected profile after switching in each direction. Each profile had a distinct localhost test cookie that identified which profile actually loaded the URL. |
| Configured Supabase project | Its public Auth settings reported both providers enabled. One temporary sign-in attempt per provider showed that Supabase forwarded `prompt=select_account`. A simulated denial for each attempt returned an error to the exact unique `127.0.0.1:3000` callback without issuing a session. The project accepted the current callback without a configuration change. |

## Live acceptance

Complete one approved sign-in each with Google and GitHub in the updated Windows app. Confirm the provider’s account chooser and match the selected account with the original RampPilot workspace or MFA screen. Repeat from the installed launcher. The steps are in the [Windows release instructions](../../desktop/RELEASING.md#allow-windows-browser-sign-in).
