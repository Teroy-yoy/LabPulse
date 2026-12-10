import os
import sqlite3
import tempfile
import unittest

os.environ.setdefault("LABPULSE_SECRET_KEY", "test-only-key")
import app as labpulse


class SyncTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "isolated.sqlite")
        self.connection = sqlite3.connect(self.db_path)
        self.connection.row_factory = sqlite3.Row
        self.connection.executescript("""
            CREATE TABLE equipment(id INTEGER PRIMARY KEY, status TEXT);
            CREATE TABLE issues(id INTEGER PRIMARY KEY, equipment_id INTEGER, status TEXT);
            INSERT INTO equipment VALUES (1, 'Limited'), (2, 'Operational');
            INSERT INTO issues VALUES (1, 1, 'Under Repair'), (2, 2, 'Reported');
        """)

    def tearDown(self):
        self.connection.close()
        self.tmp.cleanup()

    def test_limited_status_is_preserved(self):
        labpulse.synchronize_equipment_status(self.connection, 1)
        self.assertEqual(self.connection.execute("SELECT status FROM equipment WHERE id=1").fetchone()[0], "Limited")

    def test_reported_issue_does_not_change_operational(self):
        labpulse.synchronize_equipment_status(self.connection, 2)
        self.assertEqual(self.connection.execute("SELECT status FROM equipment WHERE id=2").fetchone()[0], "Operational")

    def test_multiple_issues_keep_equipment_under_repair_while_one_remains(self):
        self.connection.execute("INSERT INTO issues VALUES (3, 2, 'Under Repair')")
        self.connection.execute("INSERT INTO issues VALUES (4, 2, 'Reported')")
        labpulse.synchronize_equipment_status(self.connection, 2)
        self.assertEqual(self.connection.execute("SELECT status FROM equipment WHERE id=2").fetchone()[0], "Under Repair")

    def test_resolving_final_under_repair_issue_with_other_open_issue_keeps_repair_state(self):
        self.connection.execute("INSERT INTO issues VALUES (3, 2, 'Under Repair')")
        self.connection.execute("INSERT INTO issues VALUES (4, 2, 'Reported')")
        self.connection.execute("UPDATE equipment SET status='Under Repair' WHERE id=2")
        self.connection.execute("UPDATE issues SET status='Resolved' WHERE id=3")
        labpulse.synchronize_equipment_status(self.connection, 2)
        self.assertEqual(self.connection.execute("SELECT status FROM equipment WHERE id=2").fetchone()[0], "Under Repair")

    def test_resolving_final_open_issue_returns_equipment_to_operational(self):
        self.connection.execute("UPDATE equipment SET status='Under Repair' WHERE id=2")
        self.connection.execute("UPDATE issues SET status='Resolved' WHERE id=2")
        labpulse.synchronize_equipment_status(self.connection, 2)
        self.assertEqual(self.connection.execute("SELECT status FROM equipment WHERE id=2").fetchone()[0], "Operational")

    def test_reopened_issue_under_repair_restores_repair_status(self):
        self.connection.execute("UPDATE issues SET status='Resolved' WHERE id=2")
        self.connection.execute("UPDATE issues SET status='Under Repair' WHERE id=2")
        labpulse.synchronize_equipment_status(self.connection, 2)
        self.assertEqual(self.connection.execute("SELECT status FROM equipment WHERE id=2").fetchone()[0], "Under Repair")

    def test_limited_equipment_stays_limited_through_repair_and_resolution(self):
        self.connection.execute("UPDATE issues SET status='Resolved' WHERE id=1")
        labpulse.synchronize_equipment_status(self.connection, 1)
        self.assertEqual(self.connection.execute("SELECT status FROM equipment WHERE id=1").fetchone()[0], "Limited")
        self.connection.execute("UPDATE issues SET status='Under Repair' WHERE id=1")
        labpulse.synchronize_equipment_status(self.connection, 1)
        self.assertEqual(self.connection.execute("SELECT status FROM equipment WHERE id=1").fetchone()[0], "Limited")
        self.connection.execute("UPDATE issues SET status='Resolved' WHERE id=1")
        labpulse.synchronize_equipment_status(self.connection, 1)
        self.assertEqual(self.connection.execute("SELECT status FROM equipment WHERE id=1").fetchone()[0], "Limited")

    def test_multiple_unresolved_issues_with_repair_issue_set_repair_status(self):
        self.connection.execute("INSERT INTO issues VALUES (3, 2, 'Under Repair')")
        self.connection.execute("INSERT INTO issues VALUES (4, 2, 'Reported')")
        labpulse.synchronize_equipment_status(self.connection, 2)
        self.assertEqual(self.connection.execute("SELECT status FROM equipment WHERE id=2").fetchone()[0], "Under Repair")


if __name__ == "__main__":
    unittest.main()
