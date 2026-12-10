
import sqlite3
from pathlib import Path

DATABASE = Path(__file__).resolve().parent / "labpulse.db"

with sqlite3.connect(DATABASE) as connection:
    connection.execute("PRAGMA foreign_keys = ON")

    connection.executescript("""
    CREATE TABLE IF NOT EXISTS equipment (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        asset_code TEXT UNIQUE NOT NULL,
        name TEXT NOT NULL,
        room TEXT NOT NULL,
        condition TEXT NOT NULL DEFAULT 'Good',
        status TEXT NOT NULL DEFAULT 'Operational'
    );

    CREATE TABLE IF NOT EXISTS issues (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        equipment_id INTEGER NOT NULL,
        problem TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'Reported',
        reported_at TEXT DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (equipment_id) REFERENCES equipment(id)
    );

    CREATE TABLE IF NOT EXISTS repairs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        issue_id INTEGER NOT NULL UNIQUE,
        technician TEXT,
        repair_action TEXT,
        repair_notes TEXT,
        started_at TEXT,
        resolved_at TEXT,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP,
        updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (issue_id) REFERENCES issues(id)
    );
    """)

    columns = {row[1] for row in connection.execute("PRAGMA table_info(repairs)")}
    if "issue_id" not in columns:
        raise RuntimeError(
            "Unsupported repairs table: required issue_id column is missing; "
            "existing repair records were left unchanged."
        )

    additions = {
        "technician": "TEXT",
        "repair_action": "TEXT",
        "repair_notes": "TEXT",
        "started_at": "TEXT",
        "resolved_at": "TEXT",
        "created_at": "TEXT",
        "updated_at": "TEXT",
    }
    for name, kind in additions.items():
        if name not in columns:
            connection.execute(f'ALTER TABLE repairs ADD COLUMN "{name}" {kind}')
    if "notes" in columns and "repair_notes" in additions:
        connection.execute("""
            UPDATE repairs SET repair_notes = notes
            WHERE repair_notes IS NULL OR repair_notes = ''
        """)

    connection.execute("""
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    connection.execute("""
        INSERT OR IGNORE INTO schema_migrations(version) VALUES (1)
    """)

print("LabPulse database initialized successfully!")
