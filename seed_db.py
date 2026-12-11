"""Add the built-in sample records to an explicitly selected database."""

import argparse
import sqlite3
from pathlib import Path


def seed_database(database: str | Path) -> None:
    connection = sqlite3.connect(database)
    try:
        equipment = []
        for n in range(1, 20):
            status = (
                "Under Repair" if n in (8, 14)
                else "Limited" if n == 7
                else "Operational"
            )
            condition = "Needs Repair" if status == "Under Repair" else "Good"
            equipment.append((
                f"COMP-{n:03}", f"Computer {n:02}", "Computer Lab 01",
                condition, status,
            ))

        equipment.append((
            "PRN-001", "Printer 01", "Computer Lab 01", "Good", "Operational"
        ))
        connection.executemany("""
            INSERT OR IGNORE INTO equipment
            (asset_code, name, room, condition, status)
            VALUES (?, ?, ?, ?, ?)
        """, equipment)

        count = connection.execute("SELECT COUNT(*) FROM issues").fetchone()[0]
        if count == 0:
            for code, problem, status in (
                ("COMP-008", "Network issue", "Under Repair"),
                ("COMP-014", "Boot failure", "Under Repair"),
                ("PRN-001", "Paper jam", "Reported"),
            ):
                asset = connection.execute(
                    "SELECT id FROM equipment WHERE asset_code = ?", (code,)
                ).fetchone()
                connection.execute("""
                    INSERT INTO issues (equipment_id, problem, status)
                    VALUES (?, ?, ?)
                """, (asset[0], problem, status))
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True, type=Path)
    seed_database(parser.parse_args().database)
    print("Sample equipment and reports added successfully!")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
