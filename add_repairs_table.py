
import sqlite3
from pathlib import Path

DATABASE = Path(__file__).resolve().parent / "labpulse.db"


def create_repairs_table():
    connection = sqlite3.connect(DATABASE)

    try:
        connection.execute("""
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
            )
        """)

        connection.commit()

        print("Repair tracking table created successfully.")

        columns = connection.execute(
            "PRAGMA table_info(repairs)"
        ).fetchall()

        print("\nRepairs table columns:")

        for column in columns:
            print(f"- {column[1]} ({column[2]})")

    except sqlite3.Error as error:
        print("Database error:", error)

    finally:
        connection.close()


if __name__ == "__main__":
    create_repairs_table()
