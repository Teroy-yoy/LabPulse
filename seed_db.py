
import sqlite3

with sqlite3.connect("labpulse.db") as db:
    equipment = []

    for n in range(1, 20):
        status = (
            "Under Repair" if n in (8, 14)
            else "Limited" if n == 7
            else "Operational"
        )

        condition = "Needs Repair" if status == "Under Repair" else "Good"

        equipment.append((
            f"COMP-{n:03}",
            f"Computer {n:02}",
            "Computer Lab 01",
            condition,
            status
        ))

    equipment.append((
        "PRN-001", "Printer 01",
        "Computer Lab 01", "Good", "Operational"
    ))

    db.executemany("""
        INSERT OR IGNORE INTO equipment
        (asset_code, name, room, condition, status)
        VALUES (?, ?, ?, ?, ?)
    """, equipment)

    count = db.execute(
        "SELECT COUNT(*) FROM issues"
    ).fetchone()[0]

    if count == 0:
        reports = [
            ("COMP-008", "Network issue", "Under Repair"),
            ("COMP-014", "Boot failure", "Under Repair"),
            ("PRN-001", "Paper jam", "Reported")
        ]

        for code, problem, status in reports:
            asset = db.execute(
                "SELECT id FROM equipment WHERE asset_code = ?",
                (code,)
            ).fetchone()

            db.execute("""
                INSERT INTO issues (equipment_id, problem, status)
                VALUES (?, ?, ?)
            """, (asset[0], problem, status))

print("Sample equipment and reports added successfully!")
