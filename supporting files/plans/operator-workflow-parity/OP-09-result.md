# OP-09 result — Profile

**Local acceptance passed.** [Task](OP-09-profile.md)

The profile now follows the reference field order, identity details, dark switch presentation, and RAM scale. It retains the provider-managed sign-in email, numeric RAM input, account controls, and owner-isolated profile saves. Browser verification saved a synthetic display name, reloaded it from the disposable database, and reverted a later unsaved edit. The operator badge updated after saving. The Python profile suite also verified display-name initialization from sign-up metadata and preservation of a subsequent edited name.

The application-wide gates passed with 58 Python tests and 9 Node tests, documentation verification, a production build with 20 JavaScript chunks and a 230.49 kB largest chunk, logical PostgreSQL migration checks, proxy recovery, and the loopback journey and reports smoke. The existing Starlette TestClient deprecation warning appeared. Hosted MFA enrollment, account sign-in and recovery delivery remain staging checks.
