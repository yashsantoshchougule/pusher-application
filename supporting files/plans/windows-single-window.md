# One RampPilot window per Windows session

The source shortcut and installed launcher can reuse an API service yet each can still pass a fresh `--app` argument to Chrome or Edge. The separate sign-in test profile used a second localhost port, which the existing API checks could not detect.

Use one Windows window launcher for the two desktop entry points. Check that a candidate belongs to a Chromium app process launched with a RampPilot browser profile and a loopback app URL. Restore the existing window when possible. Serialize the find-and-open operation so simultaneous clicks share the first window. Keep the existing profile and origin for new windows. The normal browser remains available for Google and GitHub sign-in.

Verify consecutive and concurrent launches, minimized-window restoration, matching windows across ports, and reopening after closure. Run the Python and frontend checks and test the actual Windows shortcut without interrupting the operator's active window.

## Verification

- Closed the disposable sign-in window after confirming its profile contained no saved runs and its service log contained no mutating requests.
- Ran the project shortcut three times in parallel. A Windows enumeration of top-level windows found exactly one RampPilot window afterward, with the original handle. Ran the packaged runtime entry point from the checkout on a different port and confirmed it reused that window without creating a second runtime.
- The automated regression checks cover concurrent opens, minimized-window restoration, reopening after closure and excluding ordinary browser processes. The full Python suite reported 145 passed and one skipped. All 29 Node tests passed, along with the frontend build, bundle check and documentation integrity check.
- The packaged release builder includes the shared window helper. The temporary full package smoke command was blocked by the execution policy.
