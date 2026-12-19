# Deploy on Render with Neon PostgreSQL

Use this guide after reviewing the repair branch. The existing web service can keep its URL. Changing the branch, environment or start command on Render can trigger a deployment. Save the previous values privately first.

## Check the old database first

Look at the database status and expiration date in [Render Dashboard](https://dashboard.render.com/). [Render's free plan](https://render.com/docs/free) expires after 30 days, followed by a 14-day paid-upgrade window before deletion. If the data matters and the database still exists, consider the recovery cost before starting over. Free Render PostgreSQL has [no managed recovery](https://render.com/docs/postgresql-backups). A fresh database will not contain your former accounts, uploads or loan history.

If you have an export, restore it into an empty database before starting this version. Keep the original export until the migration has been verified. When multiple open loans exist for one book, resolve the real borrower from your records before retrying. Do not discard loan rows automatically.

```sql
SELECT book_id, count(*) AS open_loans
FROM transactions
WHERE NOT is_returned
GROUP BY book_id
HAVING count(*) > 1;
```

The earlier app stored file names in the database and binary files on the web server. An SQL backup alone cannot restore those files. Reattach authorized copies through Dashboard → Edit. Files previously committed to GitHub may still exist in the original branch and commit history.

## Create a free database

1. Create a project in the [Neon console](https://console.neon.tech/) on the Free plan. Pick a region near your Render service. Save the project name and database owner in your password manager.
2. Select **Connect**. Copy the PostgreSQL connection string for your project, keeping the TLS parameters. Use a direct connection for migrations, backups and this small app. Keep the full string private.
3. Check [Neon plan limits](https://neon.com/docs/introduction/plans) regularly. Free allowances can change. Large PDF collections consume storage quickly. Keep backups independent of your hosting provider.

## Configure the existing web service

In Render, open the web service connected to this repository. Keep automatic deployment paused until the reviewed code and environment are ready. A Blueprint in `render.yaml` is also available for a **new** service. It does not create or pay for a database.

| Setting | Value |
| --- | --- |
| Branch | The reviewed branch or the branch it was merged into |
| Runtime | Python 3.13 via `.python-version`. Check for an old `PYTHON_VERSION` override |
| Build command | `pip install -r requirements.txt` |
| Start command | `python init_db.py && gunicorn app:app --bind 0.0.0.0:$PORT --workers 2 --threads 3 --timeout 60` |
| Health check path | `/livez` |

If an existing Render service already runs `gunicorn app:app`, keep that command and set `LIBRARY_INIT_ON_START=1`. Each worker checks for pending migrations at startup using the database advisory lock. Omit this flag when the start command already runs `python init_db.py`.

Add these environment variables privately in the Render dashboard.

| Variable | What to enter |
| --- | --- |
| `DATABASE_URL` | Neon connection string, including TLS options. Replace the expired Render URL |
| `SECRET_KEY` | A new random secret of at least 32 characters. Keep it stable across restarts |
| `ADMIN_USERNAME` | Optional. Defaults to `admin` |
| `ADMIN_BCRYPT` | Preferred for an existing service. Set the bcrypt verifier generated locally with the command below. Use only for the first deploy or an old SHA-256 admin |
| `ADMIN_PASSWORD` | Alternative bootstrap option when using a Blueprint. Choose a unique password with at least 10 characters and at most 72 bytes. Leave unset when using `ADMIN_BCRYPT` |
| `SEED_BOOKS` | `1` to add the 12 optional starter books to a fresh library. Otherwise `0` |

A local database URL pointing to `localhost` is only for your computer. Do not expose the local PostgreSQL port to the internet. Keep the library password separate from the database password.

To create a verifier locally, run `python -c "from getpass import getpass; from dao.user_dao import hash_password; print(hash_password(getpass()))"`. Enter the password privately. Put the resulting bcrypt value in Render's `ADMIN_BCRYPT` setting. Never commit the verifier or the password.

1. Deploy the reviewed commit and check the logs for `Library schema is up to date.`
2. Open `/healthz` and expect `{"status":"ok"}`. Open `/catalog` and sign in at `/login`. Confirm the dashboard works.
3. Clear `ADMIN_PASSWORD` or `ADMIN_BCRYPT` and set `SEED_BOOKS=0` after initialization. A restart will not replace an existing bcrypt password.
4. Sign up as a student, save a title, borrow it and return it. Verify the loan appears in the admin report.

Render Free can sleep between visits. The first request may take longer. Use `/livez` for routine probes and `/healthz` for troubleshooting. The default STARTTLS email port is blocked on [Render Free](https://render.com/docs/free). Use the CSV report or configure a supported STARTTLS server and port using `SMTP_SERVER`, `SMTP_PORT`, `EMAIL_ADDRESS` and `EMAIL_PASSWORD`. Email is optional.

## Recover an administrator account

On a trusted machine with dependencies installed, set `DATABASE_URL` to the intended database in a private environment. Confirm the host and database name before continuing. Use `python init_db.py --admin admin` to set the library password interactively. Replace the final name if you chose a custom username. This does not reset your PostgreSQL login. For a forgotten Neon database password, use the provider's role settings, then update the Render connection string.

## Back up and restore

Run `python backup.py` for the configured local database or `python backup.py --remote` for a hidden prompt for a direct hosted connection URL. Use PostgreSQL client tools at least as new as your server. The script checks the archive table list, then writes a timestamped custom-format dump to `instance/backups/`. The backup contains personal information, password hashes and uploaded files. Store it encrypted outside the repository. Repeat after important changes and before deployments.

Test restores in a new, empty database that you control. Configure libpq with its host, port, username and database name, keeping the password out of shell history. The following example prompts for the password. Substitute your actual empty target values and archive path.

```sh
pg_restore --host=TARGET_HOST --username=TARGET_USER --dbname=EMPTY_DATABASE --password --no-owner --no-privileges --exit-on-error PATH_TO_DUMP
```

Point a separate test instance at the restored database. Run `python init_db.py`, check `/healthz`, verify counts and open a known record before switching over. If the original database is still intact, keep it until these checks pass.
