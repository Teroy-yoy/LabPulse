# Deployment and staging preparation

LabPulse has not been deployed. This guide records a candidate staging setup; it is not a production approval or a deployment credential checklist.

## Recommended portfolio host

For a small demonstration, PythonAnywhere is the simplest fit because it provides managed Python WSGI hosting, HTTPS, and persistent account storage without requiring a separate database service. The current Developer plan is advertised at **US$10/month**; confirm current terms, quotas, taxes, and storage limits before purchase. The free Beginner plan is suitable for a constrained preview only, not an always-on staging environment. Pricing source: [PythonAnywhere plans](https://www.pythonanywhere.com/pricing/).

Alternatives:

| Host | Suitability | Cost and trade-offs |
| --- | --- | --- |
| PythonAnywhere | Recommended for this Flask + SQLite portfolio demo | Developer currently lists at US$10/month, includes managed web app and SSL; simple WSGI setup. Check current quota and backup terms. |
| Render | Familiar Git-based service deployment | Pricing varies by service size and persistent storage. A persistent disk must be attached for SQLite; free service storage is not appropriate for persistent user data. Check [current pricing](https://render.com/pricing) and [persistent disk details](https://render.com/docs/disks). |
| Fly.io | Flexible container/VM deployment | Usage-based compute and volumes; more operational work, and volumes are not replicated automatically. See [pricing](https://www.fly.io/docs/about/pricing/) and [volume behavior](https://fly.io/volumes/). |

SQLite remains appropriate for a single-instance portfolio demonstration with light use and one persistent disk. If the system needs multiple application instances, substantial concurrent writes, operational guarantees, or regulated laboratory records, use a managed PostgreSQL service and design/test that migration before deployment.

## Runtime configuration

`wsgi.py` exports the Flask application as both `app` and `application`. A managed WSGI host should point its WSGI configuration at this module. Configure these values in the host's secret/environment settings; do not commit them:

- `LABPULSE_SECRET_KEY`: long random secret, unique per environment.
- `LABPULSE_DATABASE`: absolute path on persistent storage, outside the checked-out release directory.
- `LABPULSE_COOKIE_SECURE=1`: enable once HTTPS is active.
- `LABPULSE_TRUSTED_HOSTS`: exact hostnames, comma-separated, for the deployed host.

Run versioned migrations explicitly against the staging database path before starting the WSGI app. Create the first administrator through `user_admin.py`. Create and verify an off-host backup before migration. Keep staging data fictional; never upload a local working database or backup.

## Backup retention recommendation

The application does not schedule or prune backups. For a small staging/demo instance, retain daily backups for 30 days and monthly backups for 12 months, encrypt the storage, keep at least one copy outside the hosting account, and perform a restore drill at least quarterly. Confirm applicable retention and privacy rules with the data owner before storing real records. These are operating recommendations, not automated guarantees in LabPulse.

Migration quarantines orphan legacy repair rows in `legacy_repair_quarantine`, preserving their JSON record and reason. Review and reconcile those rows against source records before treating them as active repairs. Do not delete quarantined data merely to make the migration report clean.

## Staging checklist (not executed)

1. Create an authenticated staging service/account and store no real laboratory or personal data. Network-level privacy must be configured separately if required.
2. Configure a persistent data path, secret key, trusted host, and HTTPS-only secure cookies.
3. Install the pinned application requirements and configure the WSGI entry point as `wsgi:application` (or the provider's equivalent).
4. Initialize a new staging database at its explicit persistent path, then create the initial administrator.
5. Run the full test suite and dependency audit before release; run a smoke test on staging after owner approval to create the service.
6. Verify a backup and restore drill, logs, and recovery access. Define an owner and retention schedule before accepting user records.

No cloud account, staging service, DNS record, or deployment has been created as part of this repository work. Public deployment requires separate owner approval.
