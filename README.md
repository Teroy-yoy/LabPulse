# LabPulse

LabPulse is a Flask application for managing laboratory equipment, issue reports, and maintenance activity. It provides authenticated, role-based workflows and stores data in SQLite for a single local application instance.

## Screenshots

**Dashboard** — Summary of equipment status and recent issue reports.

<img src="docs/screenshots/dashboard-wide.png" alt="LabPulse dashboard with fictional demonstration records" width="100%">

**Equipment Management** — Equipment registry with condition, status, and available actions.

<img src="docs/screenshots/equipment-wide.png" alt="LabPulse equipment management page with fictional demonstration records" width="100%">

## The problem

Equipment details, issue reports, and maintenance notes are often tracked separately. LabPulse links reported issues to equipment and keeps their current status and repair activity available in one local application.

## Features

- Register, search, filter, edit, and delete equipment records, subject to linked-issue deletion restrictions.
- Track equipment condition (`Good`, `Needs Repair`, or `Damaged`) and operational status (`Operational`, `Limited`, or `Under Repair`).
- Report and manage issues linked to equipment, filter issue records, and view issue details.
- Move issues through `Reported`, `Under Repair`, `Resolved`, and `Closed`, with supported reopening transitions.
- Synchronize equipment status with linked issue statuses. A reported issue alone does not change operational equipment; an under-repair issue does. The manually assigned `Limited` status is preserved, and equipment under repair returns to operational when all linked issues are resolved or closed.
- Record multiple repair events with technician, action, notes, start and resolution times, and the user who recorded each event. Repair events are append-only in the application and database.
- Authenticate users with administrator, technician, and viewer roles. Passwords are stored as hashes; POST forms require a session CSRF token.
- Attribute equipment and issue creation or updates to authenticated users. Existing records migrated from older databases have no user attribution and remain unattributed.
- Initialize a fresh database or apply versioned migrations with a pre-migration backup for an existing database.

## Technology

| Technology | Use |
| --- | --- |
| Python | Application and database management code |
| Flask 3.1.3 | Routes, sessions, and request handling |
| SQLite | Relational storage for local use |
| Jinja | Server-rendered HTML templates |
| HTML and CSS | Forms, tables, and interface styling |
| `unittest` | Automated tests using isolated temporary databases |

## How it works

Flask routes validate form submissions, enforce authentication and role permissions, and render pages from `templates/`. Equipment and issues are stored in SQLite and linked by equipment ID. Relevant issue changes recalculate equipment status. Repair submissions create new rows in `repair_events`; database triggers prevent changing or deleting those events. Older repair rows are retained in the `repairs` table and copied into the event table during migration.

Database setup and upgrades are explicit. Importing or starting the Flask application does not create or migrate a database. `init_db.py` delegates to the versioned migration manager and requires the exact database path. Existing databases are backed up before pending migrations. Legacy repair records with missing issue links are preserved in `legacy_repair_quarantine` for review; no issue relationship is invented. Migrations are transactional, but operators should retain and verify backups before any production use.

## Windows setup

Open PowerShell in the project folder. Create and activate a virtual environment, then install the pinned dependency:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Activation is optional; you can invoke `\.venv\Scripts\python.exe` directly. Set a random secret key for this PowerShell session and choose the database file explicitly:

```powershell
$env:LABPULSE_SECRET_KEY = python -c "import secrets; print(secrets.token_hex(32))"
$env:LABPULSE_DATABASE = Join-Path (Get-Location) "labpulse.db"
```

Initialize the database at that exact path:

```powershell
python init_db.py --database $env:LABPULSE_DATABASE
```

Create the first administrator account. The command prompts for a password (minimum 12 characters) so it is not included in the command line:

```powershell
python user_admin.py --database $env:LABPULSE_DATABASE create --username admin --role admin
```

The password is stored as a one-way hash. Use a unique secret key and strong account passwords. These commands are for a local development installation; they do not configure a public deployment.

### Optional sample data

To add the built-in sample records to the selected database, run:

```powershell
python seed_db.py --database $env:LABPULSE_DATABASE
```

Choose an empty demonstration database if you want sample records; do not run seeding against a database containing records you need to preserve.

## Run the application

In the same PowerShell session, with the environment variables set and database initialized:

```powershell
python app.py
```

Open [http://127.0.0.1:5000](http://127.0.0.1:5000) and sign in with the administrator account you created. The built-in Flask server binds to the local machine and is intended for development only.

Optional deployment-related environment settings include `LABPULSE_COOKIE_SECURE=1` to mark session cookies secure when served over HTTPS and `LABPULSE_TRUSTED_HOSTS` for a comma-separated trusted-host list. These settings alone do not make the application deployment-ready.

## Migrations, backups, and restore

The migration manager requires explicit paths and supports `migrate`, `backup`, and `restore`. Store manual backups outside the project folder. For example:

```powershell
$backupFolder = Join-Path $env:USERPROFILE "Documents\LabPulse-backups"
New-Item -ItemType Directory -Force $backupFolder | Out-Null
python database_manager.py backup --database $env:LABPULSE_DATABASE --output (Join-Path $backupFolder "labpulse-before-change.backup")
```

To apply pending migrations explicitly:

```powershell
python database_manager.py migrate --database $env:LABPULSE_DATABASE
```

The migration command creates a timestamped pre-migration backup before changing an existing database. For restoration, specify the backup and exact target database. The current target is backed up before it is replaced:

```powershell
python database_manager.py restore --backup (Join-Path $backupFolder "labpulse-before-change.backup") --database $env:LABPULSE_DATABASE
```

After restoration, verify that the application starts and that the expected records are present. Keep backup files protected and separate from the project repository.

### User administration

Create accounts with the `create` command above. To change a user's role, enable or disable an account, or reset a password, use:

```powershell
python user_admin.py --database $env:LABPULSE_DATABASE set-role --username technician1 --role technician
python user_admin.py --database $env:LABPULSE_DATABASE set-active --username technician1 --active yes
python user_admin.py --database $env:LABPULSE_DATABASE set-password --username technician1
```

Password reset commands prompt securely. The utility prevents demoting or deactivating the last active administrator.

## Deployment preparation

The WSGI entry point is `wsgi:application`. A candidate staging architecture and setup checklist are documented in [Deployment and staging preparation](docs/DEPLOYMENT.md). No service has been created or deployed. Do not use a free or ephemeral filesystem for a database containing records that must persist.

## Run the tests

From the project folder, run the complete suite with the project virtual environment:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Tests use temporary SQLite databases. Migration tests create isolated legacy fixtures and verify backups, record preservation, and integrity; they do not use the project's `labpulse.db`.

## Project structure

```text
LabPulse-Working/
├── app.py                    # Flask routes, access control, and application logic
├── database_manager.py       # Versioned migrations, backup, and restore
├── init_db.py                # Explicit database initialization/migration entry point
├── user_admin.py             # Local account administration CLI
├── wsgi.py                   # WSGI application entry point
├── add_repairs_table.py      # Compatibility entry point for repair-table migration
├── seed_db.py                # Optional sample-data script for a chosen database
├── requirements.txt          # Pinned Python dependency
├── static/                   # Application styles
├── templates/                # Jinja pages and forms
├── docs/DEPLOYMENT.md        # Hosting recommendation and staging checklist
└── tests/                    # Authentication, lifecycle, synchronization, and migration tests
```

## Project status and limitations

LabPulse is a local portfolio project. It has authentication, role checks, explicit migrations, and backup/restore utilities, but it has not been deployed or independently validated for production laboratory operations.

- The app uses SQLite and the built-in Flask development server, bound to localhost. It has no production web-server or deployment configuration.
- A single SQLite file is intended for local use. Concurrent multi-user workloads, operational monitoring, and disaster-recovery procedures have not been validated.
- Legacy equipment and issue records receive no historical user attribution during migration. Existing repair rows are retained and copied to `repair_events`; their actor is unknown and remains blank.
- Legacy repair rows without a valid issue link are quarantined, not attached to invented issues. They require manual review and are not shown as active repair events until reconciled.
- Equipment with linked issue history cannot currently be deleted. Issues with associated repair records cannot currently be deleted.
- User accounts are managed through a local command-line utility; there is no self-service registration, account recovery workflow, or multi-factor authentication.
- Backups are created and restored by local commands. Off-site storage, scheduled backups, and restore drills are operational responsibilities and are not automated by the app.
- No public deployment, production readiness, or suitability for regulated laboratory use is claimed.
