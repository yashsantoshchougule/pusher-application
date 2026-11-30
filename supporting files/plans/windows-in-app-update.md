# Implementation prompt for RampPilot Windows updates

Build the first installable Windows beta and its in-app update flow. On startup, an installed older RampPilot should check the configured release feed. Show the new version and offer **Update now** and **Later**. After consent, download and verify the release, wait for ongoing load tests, dry runs, and report persistence, then restart the local service with the new version. Keep the existing browser profile, SQLite database, authentication configuration, history, reports, and settings.

## Scope and evidence

- The current shortcut requires the project checkout, Node, and a Python virtual environment. The packaged version must include a Python runtime, locked backend dependencies, and compiled frontend assets. Chrome or Edge is used for the standalone window. Retain the existing development launch path.
- Use per-user Windows installation and keep binaries separate from existing RampPilot user data. Use one installed launcher and versioned release directories. Use the same installer for first installation and to stage an update. Activate a staged version only after its service and UI are ready.
- Host a small signed release manifest and the matching Windows installer over HTTPS. Pin the publisher's public key in the installation. Compare beta versions numerically. Reject invalid signatures, unsafe download URLs, and wrong hashes or sizes before running downloaded code. Keep the private key and server secrets out of the product. Public Supabase Auth settings can be supplied at build time. A publisher can keep the test engine local while hosting the release files.
- Serve update status over the existing loopback application origin. Accept installation consent only from the same origin. Prevent new work once the verified package is ready to apply. Let the existing engine finish and persist results. Perform a controlled shutdown, verify the new runtime, and retain the previous version if startup fails.
- Limit changes to packaging, version discovery, install coordination, the update notice, and release verification. Keep hosted execution and development behavior intact. Do not publish, push Git changes, or alter the live user's installation during testing.

## Verification before completion

Run a two-version Windows upgrade from a disposable installation and HTTPS test feed. Verify the banner and consent path, invalid signature and package rejection, report persistence during the wait, restart on the second version, persistence of saved data, and recovery when the new process fails to start. Verify a first install can run without developer tools. Run the relevant tests, project test suites, and production frontend build. Record any release step requiring the publisher's signing identity or a live download address as pending until verified.

References: [Python Windows runtime bundling](https://docs.python.org/3/using/windows.html), [Inno Setup per-user installations](https://jrsoftware.org/inno-setup/documentation/topic_setup_privilegesrequired.htm), and [Windows executable signing](https://learn.microsoft.com/en-us/windows/win32/seccrypto/using-signtool-to-sign-a-file).

## Verification status

- The browser fixture showed the version notice. **Later** dismissed it and **Update now** selected the requested beta and showed the wait message.
- Automated checks passed for release signatures, version ordering, loopback consent, waiting for current work, activation after readiness, and restoring the previous SQLite data when the candidate fails.
- The Windows loopback integration also held a real report write open with an update waiting. Once the write finished, the saved report was readable through the Reports API and the app became eligible to restart.
- Inno Setup compiled both the disposable installer and the public installer template. The real beta upgrade remains open. Windows Code Integrity events 3033 and 3077 identify unsigned bundled native modules that did not meet this PC's signing policy. The release builder now signs those files before startup checks and verifies their signatures. A Windows-approved signing identity or separate Windows test environment is needed to rerun the installed beta upgrade.
- A second local check compiled two disposable installer fixtures. Windows App Control blocked the first installer from launching. The Windows update verification workflow provides a separate Windows Server 2025 lane for the full test. The workflow is prepared in the checkout and has yet to run on GitHub.
- The latest local verification passed 125 backend tests, 23 frontend tests, the frontend production build, bundle size, and documentation integrity. The native PostgreSQL test was skipped because its test service was unavailable.
