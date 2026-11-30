# Windows Google sign-in focus

Clicking Google should open a regular Chrome window in front. Remove the desktop waiting panel from this provider's flow. On completion, restore the exact RampPilot window that initiated the attempt. Keep the existing browser profile selection and OAuth session checks.

1. Identify the new Chrome window with a bounded native lookup. Record both the initiating RampPilot window and the newly opened browser when identifiable. Respect Windows foreground restrictions and use taskbar attention when needed.
2. Remove the Google waiting panel. Detect closure of the tracked window while polling and restore the Google control on failure or expiry.
3. Acknowledge the local handoff after the SDK accepts the session. Bind activation to the current loopback origin and the single-use attempt key. Exercise cancellation, exact-window activation, and the unchanged GitHub path.

## Verification

- A native Windows check with a local test page confirmed that the uniquely identified Chrome window opened in front. The return request brought the original RampPilot window forward. Closing the test window was detected while the original app stayed open.
- The automated checks cover closure, expiry, a single-use completion acknowledgement, GitHub compatibility, and the taskbar fallback. The full Python suite reported 150 passed and one skipped. All 30 frontend tests passed, along with the production build, bundle check and documentation check.
- The native check used a local test page. A complete sign-in with a real Google account and a newly installed package remain release checks. Reopening an already running project copy loads the updated local service.
