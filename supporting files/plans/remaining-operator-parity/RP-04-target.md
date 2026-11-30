# RP-04 — Verify Target

## Implementation prompt

The website WAF guide can change the reportable endpoint before a one-request reachability check. The application always submits the saved endpoint. Add a path input scoped to the active verified origin in `EdgeDiagnosticsView.jsx`; prefill the saved path and reset the input/result on Guard change. Preserve sandbox selection from the verified target and preserve the existing POST, method, Guard, device, and destination validation.

In a pure input helper, require a root-relative path and reject host replacements, query strings and fragments. Construct the URL against the active target without carrying its saved query. Test an alternate same-origin route, empty or malformed paths, and a change of host. Run the target policy suite and Node tests. No network checks against external targets, database writes, or modifications to the probe service are needed.
