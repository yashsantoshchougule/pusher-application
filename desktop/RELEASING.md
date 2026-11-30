# RampPilot Windows releases

The desktop build is for 64-bit Windows. The setup program installs for the current Windows user and bundles the Python runtime, locked dependencies, and compiled UI. The previous shortcut-only build needs the setup program once. The new shortcut uses the same local database and browser profile when launched under the same Windows account and loopback port.

## Build and publish

1. On the Windows build PC, sync the locked Python 3.12 environment and install the frontend dependencies. Install the Inno Setup compiler from its official source. You will also need a trusted Windows code-signing identity.
2. Generate one Ed25519 signing key for the update feed and store the private key outside the workspace in a protected signing location. Keep the same key for all versions on this feed. A different key or feed address requires a new setup installation.
3. Choose a stable HTTPS URL for the feed, such as `https://downloads.example.com/ramppilot/beta/latest.json`. Use a unique, versioned HTTPS URL for each installer. Set `RAMPPILOT_PUBLIC_SUPABASE_URL` and `RAMPPILOT_PUBLIC_SUPABASE_KEY` to public Auth settings. Keep service keys, database passwords, and OAuth secrets out of the installer. Verify the Supabase redirect allowlist includes the app's existing loopback callback.
4. From the repository root, build into an empty output folder. Replace the example URLs and local paths with the release values. Put the signing command last, with its existing code-signing and timestamp options. The build uses it for the installer and any included executables or native libraries without a valid Windows signature.

```powershell
& .\.venv\Scripts\python.exe -m desktop.build_release `
  --version 0.1.0-beta.1 `
  --feed-url https://downloads.example.com/ramppilot/beta/latest.json `
  --installer-url https://downloads.example.com/ramppilot/beta/RampPilot-0.1.0-beta.1-Windows-x64-Setup.exe `
  --signing-key C:\release-keys\RampPilot.pem `
  --output C:\release-output\0.1.0-beta.1 `
  --iscc 'C:\Program Files\Inno Setup 7\ISCC.exe' `
  --sign-tool signtool.exe sign /a /fd SHA256
```

5. Upload the signed setup program over HTTPS. Check it is reachable at the exact signed address. Publish `latest.json` last at the stable feed URL. Give new users the setup program. Installed copies download the same setup program when a user chooses **Update now**. For a new version, repeat with a higher version and leave the feed URL and key unchanged. The app checks on startup and periodically while its local service is running.

## Allow Windows browser sign-in

Verify that the build’s Supabase Auth project accepts `http://127.0.0.1:3000/api/desktop/oauth/callback/*`. The configured RampPilot project returned to this address in cancelled Google and GitHub sign-in checks. If a different project rejects it, add the address under **Auth → URL Configuration → Redirect URLs**. The asterisk matches one attempt identifier. Check each supported loopback port. Keep the existing redirects for email links, password recovery and the hosted app. Google and GitHub still use the Supabase callback configured with each provider.

On Windows, check Google and GitHub sign-in with test accounts. Leave two regular Chrome profiles open and alternate which one was used last. Check that the provider tab opens in that profile, presents its account chooser where available, and signs in to the original RampPilot window. Check cancellation and retry, and repeat from the installed shortcut before publishing. [Supabase redirect URL configuration](https://supabase.com/docs/guides/auth/redirect-urls)

## Verify before publishing

- On a clean Windows profile or VM, use the signed setup program and exercise sign-in, an authorized small test, and the saved report. Check that the shortcut opens the application with the normal loopback origin.
- Install the previous beta and point its build at a dedicated test feed. Publish the next beta to that feed. Check **Later**, then use **Update now** during a small test and verify the report is available after restart. Exercise a bad upload and confirm the old version remains usable.
- To repeat the disposable local integration test, set `PYTHONPATH` to the repository root and run `python "supporting files/testing/verification/desktop_update_e2e.py" --iscc <path-to-ISCC.exe>` through the locked virtual environment. It builds test-only releases with a throwaway feed signing key and temporary TLS certificate. On a PC with Windows App Control, pass your approved Windows signing command last using `--sign-tool`.
- GitHub Actions runs the **Windows update verification** workflow for related pull requests or a manual run. It uses a disposable Windows runner and the loopback test feed. Verify the separately signed public packages on the Windows versions you plan to support.

References [Inno Setup per-user mode](https://jrsoftware.org/inno-setup/documentation/topic_setup_privilegesrequired.htm) and [Microsoft installer signing](https://learn.microsoft.com/en-us/windows/win32/seccrypto/using-signtool-to-sign-a-file).
