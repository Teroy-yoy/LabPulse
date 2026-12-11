# LabPulse

LabPulse is a Flask application for tracking laboratory equipment, reported issues, and repair details in a local SQLite database. It provides a small, browser-based workflow for keeping equipment records and maintenance status in one place.

## Screenshots

**Dashboard** — At-a-glance equipment status and recent issue reports.

<img src="docs/screenshots/dashboard-wide.png" alt="LabPulse dashboard with demo equipment and issue summary" width="100%">

**Equipment Management** — Searchable equipment registry with condition, status, and available actions.

<img src="docs/screenshots/equipment-wide.png" alt="LabPulse equipment management page with fictional demo records" width="100%">

## The problem

Equipment details, issue reports, and repair notes can be difficult to track when they are kept in separate records. LabPulse connects equipment records with their issues and repair information, making it easier to review current condition, status, and maintenance activity.

## Features

- Register, search, filter, edit, and delete equipment records.
- Track equipment condition (`Good`, `Needs Repair`, or `Damaged`) and operational status (`Operational`, `Limited`, or `Under Repair`).
- Report and manage issues linked to equipment.
- Filter issue records and view individual issue details.
- Move issues through `Reported`, `Under Repair`, `Resolved`, and `Closed` statuses, with transition rules that allow reopening closed issues as reported or under repair.
- Record repair technician, action, notes, start time, and resolution time.
- Synchronize equipment status with linked issues: reported issues alone do not change operational equipment; an under-repair issue sets operational equipment to under repair; `Limited` is preserved; and equipment under repair returns to operational when all linked issues are resolved or closed.
- Protect POST requests with a session-based CSRF token.
- Initialize a fresh local database or extend supported existing repair-table layouts with the explicit initialization script.

## Technology

| Technology | Use |
| --- | --- |
| Python | Application language |
| Flask 3.1.3 | Web framework |
| SQLite | Local relational database |
| Jinja templates | Server-rendered HTML pages |
| HTML and CSS | Forms, tables, and interface styling |
| `unittest` | Automated tests |

## How it works

The Flask routes handle equipment and issue forms and render pages from the templates in `templates/`. Records are stored in `labpulse.db` using SQLite. Issues refer to equipment, and the application recalculates equipment status after relevant issue or equipment changes. Repair information is stored in the existing repairs table and displayed with issue details.

Database setup is explicit: `init_db.py` creates the tables for a new installation and adds supported missing repair fields when it finds an existing repairs table. It refuses an existing repairs table without the required `issue_id` column rather than inventing links for old records. Starting or importing the Flask app does not initialize or migrate the database.

## Windows setup

Open PowerShell in the project folder. Create and activate a virtual environment, then install the pinned dependency:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

If PowerShell blocks activation, call the environment interpreter directly as shown below; activation is optional.

Set a private secret key for the current PowerShell session. This example generates a random value and keeps it in the process environment:

```powershell
$env:LABPULSE_SECRET_KEY = python -c "import secrets; print(secrets.token_hex(32))"
```

Initialize the database:

```powershell
python init_db.py
```

The script creates `labpulse.db` in the project folder. Back up an existing database before running initialization against it. Initialization is safe to repeat for supported layouts, but it is not a substitute for a backup.

## Run the application

With the virtual environment active and `LABPULSE_SECRET_KEY` set in the same PowerShell session:

```powershell
python app.py
```

Open [http://127.0.0.1:5000](http://127.0.0.1:5000). The application listens on the local machine.

## Run the tests

From the project folder, run the isolated test suite with the virtual environment interpreter:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

The tests use temporary SQLite databases and copied initializer scripts where needed; they do not require the project database.

## Project structure

```text
LabPulse-Working/
├── app.py                  # Flask routes and application logic
├── init_db.py              # Explicit database initialization and compatibility updates
├── add_repairs_table.py    # Separate legacy repair-table helper
├── seed_db.py              # Optional sample-data script
├── requirements.txt         # Python dependencies
├── static/
│   └── labpulse.css         # Interface styles
├── templates/               # Jinja HTML pages
└── tests/                   # Synchronization, lifecycle, repair, and initialization tests
```

## Project status and limitations

LabPulse is a local portfolio project with working equipment, issue, repair, and isolated automated-test workflows. It has not been presented as a public deployment or production service.

- The application uses a local SQLite file and does not include a deployment setup.
- There is no user account, login, or role-based access system; the session secret and CSRF protection do not provide user authentication.
- The built-in Flask server is configured for local use.
- An existing repairs table without `issue_id` is unsupported and causes initialization to stop with an error, preserving the existing table data.
- Repair history uses the current one-record-per-issue structure; this project does not provide a multi-entry repair-history design.
- Equipment with linked issue history cannot currently be deleted.
- Issues with associated repair records cannot currently be deleted.
