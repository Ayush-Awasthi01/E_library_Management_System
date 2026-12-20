# Operating the library

Deploy the same Git commit tested by CI. Use Python 3.13 and the locked platform wheels for Linux or Windows x86-64. Rerun CI after changing any pinned package or wheel hash. CI starts the production server on a disposable PostgreSQL database, then checks keyboard focus, horizontal overflow and automated accessibility criteria on four pages.

## Identity

Store DATABASE_URL, SECRET_KEY and LIBRARY_MFA_KEY in the hosting provider's secret settings. Generate LIBRARY_MFA_KEY once with the cryptography Fernet key generator. Keep a secure backup of it with database recovery material. Rotating it without re-encrypting enrolled accounts would break authenticator access. Local installations without that setting derive their local encryption key from SECRET_KEY. A database migration does not require resetting passwords. Existing bcrypt verifiers remain valid. New and changed passwords use Argon2id.

Existing administrators finish authenticator setup after signing in with their existing password. Save all eight recovery codes privately. A recovery code starts replacement enrollment after password verification. Save the replacement codes. Students can opt in when signing in and must enroll before changing a password. Password changes require the current password and a fresh authenticator code. A password reset preserves the second factor.

## Database

This is one library. The application has no multi-library tenant model. Use a direct Neon PostgreSQL URL. The startup migration takes a transaction lock. LIBRARY_INIT_ON_START=1 enables the migration for services running gunicorn app:app. The migration operator needs schema ownership and permission to provision the restricted NOLOGIN role elibrary_web_v3. The server assumes that effective role on fresh connections and verifies that all three private tables are covered by row-level security. Reader identity is transaction-local. Render startup should use the direct connection without a transaction pooler. For local development without role creation privileges, use an isolated operator-provisioned test database for policy checks.

## Budgets and telemetry

The general fixed windows allow 180 requests per minute, 40 per five seconds and 45 changes per minute per signed-in account or anonymous IP. IP forwarding trusts one hop only when running on Render. Verify the proxy topology when moving providers. Separate ten-minute caps include 45 login requests per address, 15 per account, 10 attempts per pair, eight registrations per address, 20 book submissions per identity and three reminder sends per identity. A successful login resets the pair counter. Verification and password changes share eight proofs per account in five minutes and 25 per address in ten minutes. CSV downloads allow ten and documents allow 20 per identity per minute. Each budget can be consumed within its window. Static assets allow 240 requests per IP per minute per process. Health, liveness and unmatched routes allow 120 each per address per minute per process. These process-local counters preserve liveness when the database sleeps.

Use the response X-Request-ID to locate the structured event in application logs. The event includes UTC time, method, route template, status and elapsed milliseconds. Restrict access to provider logs and configure retention and notification recipients in the hosting workspace. Use /livez for process checks and /healthz for database readiness. Rehearse any alarm with an approved staging receiver. Real SMTP delivery requires a reachable TLS-capable SMTP service and managed sender credentials.

## Release and recovery

Keep a separate Neon recovery branch or an encrypted independent backup before migrating. Rehearse migrations on a separate branch and compare existing record counts. No data reload is required. See DEPLOY.md for the local backup and restore workflow. Test the application, including authentication, against an isolated restore before switching databases. For a failed rollout, preserve the current database and any newer writes. Prefer rolling forward with a reviewed correction. Redeploy only an MFA-compatible build against migrated records. Avoid reverting to password-only authentication. Do not overwrite the production branch from an old copy.
