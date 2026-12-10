# LabPulse

Laboratory Asset & Maintenance Management System built with Flask and SQLite.

## Run locally

1. Create and activate a Python virtual environment.
2. Install dependencies with `python -m pip install -r requirements.txt`.
3. Set `LABPULSE_SECRET_KEY` in the process environment to a private random value. Do not commit the value.
4. Run `python init_db.py` to create or safely extend the database schema.
5. Run `python app.py` and open `http://127.0.0.1:5000`.

`init_db.py` is additive and can be run more than once. Back up an existing database before applying schema changes. The app does not run migrations when imported or started.

## Tests

Run the isolated regression suite with `python -m unittest discover -s tests`.
Tests use temporary SQLite databases and do not use the project database.
