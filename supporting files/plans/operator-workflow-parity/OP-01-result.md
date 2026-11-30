# OP-01 result — Sign-in, sign-up, and recovery

**Local acceptance passed. Hosted sign-in and reset delivery remain pending.** [Task](OP-01-auth.md)

The sibling split card and account modes replaced the compact auth entry. Signup now sends trimmed names and the existing terms metadata. New profile creation accepts bounded display metadata. Browser checks at the synthetic Auth preview observed both modes, name fields, disabled registration and provider controls, show and hide, reset request, and invalid-link handling. The preview made no hosted Auth requests.

The task uses one optimized 36 KB still from the reference sequence. The app keeps the established sign-in default, dark palette, explicit OAuth consent, persistent sign-in sessions, MFA, and in-memory recovery isolation.

Verification passed with 8 frontend tests, 9 control-plane Python tests, the Vite build, and the bundle gate at 230.49 kB. The existing Starlette TestClient deprecation warning was present.
