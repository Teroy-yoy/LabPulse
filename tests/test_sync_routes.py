import os
import sqlite3
import tempfile
import unittest

os.environ.setdefault("LABPULSE_SECRET_KEY", "test-only-key")
import app as labpulse
from tests.test_support import login_client, prepare_user


class SyncRouteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "routes.sqlite")
        self.original_database = labpulse.DATABASE
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self.restore_database)
        labpulse.DATABASE = self.path
        db = sqlite3.connect(self.path)
        try:
            db.executescript("""
                CREATE TABLE equipment(id INTEGER PRIMARY KEY, asset_code TEXT, name TEXT, room TEXT, condition TEXT, status TEXT);
                CREATE TABLE issues(id INTEGER PRIMARY KEY, equipment_id INTEGER, problem TEXT, status TEXT, reported_at TEXT DEFAULT CURRENT_TIMESTAMP);
                CREATE TABLE repairs(id INTEGER PRIMARY KEY, issue_id INTEGER UNIQUE, technician TEXT, repair_action TEXT, repair_notes TEXT, started_at TEXT, resolved_at TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP, updated_at TEXT DEFAULT CURRENT_TIMESTAMP);
                INSERT INTO equipment VALUES (1,'E-1','One','R1','Good','Operational');
                INSERT INTO equipment VALUES (2,'E-2','Two','R2','Good','Operational');
                INSERT INTO equipment VALUES (3,'E-3','Three','R3','Good','Limited');
                INSERT INTO issues VALUES (1,1,'Reported issue','Reported',CURRENT_TIMESTAMP);
                INSERT INTO issues VALUES (2,1,'Repair issue','Under Repair',CURRENT_TIMESTAMP);
                INSERT INTO issues VALUES (3,2,'Open issue','Reported',CURRENT_TIMESTAMP);
                INSERT INTO issues VALUES (4,3,'Limited repair','Under Repair',CURRENT_TIMESTAMP);
            """)
        finally:
            db.close()
        prepare_user(self.path)
        self.client = labpulse.app.test_client()
        login_client(self.client)

    def restore_database(self):
        labpulse.DATABASE = self.original_database

    def execute(self, sql, args=()):
        db = sqlite3.connect(self.path)
        try:
            result = db.execute(sql, args)
            db.commit()
            return result.rowcount
        finally:
            db.close()

    def rows(self, sql, args=()):
        db = sqlite3.connect(self.path)
        try:
            return db.execute(sql, args).fetchall()
        finally:
            db.close()

    def post(self, url, data):
        with self.client.session_transaction() as session:
            token = session.setdefault("csrf_token", "sync-route-token")
        return self.client.post(url, data={**data, "csrf_token": token})

    def test_create_reported_issue_preserves_operational_equipment(self):
        response = self.post("/issues/report", {"equipment_id": "2", "description": "New report"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.rows("SELECT status FROM equipment WHERE id=2")[0][0], "Operational")
        self.assertEqual(self.rows("SELECT status FROM issues WHERE equipment_id=2 ORDER BY id DESC LIMIT 1")[0][0], "Reported")

    def test_edit_issue_status_and_reassignment_sync_both_equipment(self):
        self.execute("UPDATE equipment SET status='Under Repair' WHERE id=1")
        self.execute("UPDATE issues SET status='Resolved' WHERE id=1")
        response = self.post("/issues/2/edit", {"equipment_id": "2", "problem": "Moved repair", "status": "Under Repair"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.rows("SELECT status FROM equipment WHERE id IN (1,2) ORDER BY id"), [("Operational",), ("Under Repair",)])
        self.assertEqual(self.rows("SELECT equipment_id, status FROM issues WHERE id=2"), [(2, "Under Repair")])

    def test_quick_status_route_resolves_final_repair_and_returns_equipment_operational(self):
        self.execute("UPDATE equipment SET status='Under Repair' WHERE id=1")
        self.execute("UPDATE issues SET status='Resolved' WHERE id=1")
        response = self.post("/issues/update/2", {"status": "Resolved"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.rows("SELECT status FROM equipment WHERE id=1"), [("Operational",)])

    def test_repair_form_status_change_sets_equipment_under_repair(self):
        response = self.post("/issues/repair/3", {"technician": "QA", "repair_action": "Inspect", "repair_notes": "", "started_at": "", "resolved_at": "", "status": "Under Repair"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.rows("SELECT status FROM issues WHERE id=3"), [("Under Repair",)])
        self.assertEqual(self.rows("SELECT status FROM equipment WHERE id=2"), [("Under Repair",)])

    def test_delete_issue_keeps_equipment_under_repair_while_other_open_issue_remains(self):
        self.execute("UPDATE equipment SET status='Under Repair' WHERE id=2")
        self.execute("UPDATE issues SET status='Resolved' WHERE id=3")
        self.execute("INSERT INTO issues(equipment_id,problem,status) VALUES (2,'Remaining','Reported')")
        response = self.post("/issues/3/delete", {})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.rows("SELECT status FROM equipment WHERE id=2"), [("Under Repair",)])
        self.assertEqual(self.rows("SELECT COUNT(*) FROM issues WHERE equipment_id=2"), [(1,)])

    def test_manual_equipment_status_is_overridden_by_unresolved_repair_issue(self):
        response = self.post("/equipment/edit/1", {"asset_code": "E-1", "name": "One", "room": "R1", "condition": "Good", "status": "Operational"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.rows("SELECT status FROM equipment WHERE id=1"), [("Under Repair",)])

    def test_limited_with_repair_issue_and_after_all_issues_resolved_stays_limited(self):
        self.execute("UPDATE issues SET status='Resolved' WHERE equipment_id=3")
        self.assertEqual(self.post("/issues/update/4", {"status": "Resolved"}).status_code, 302)
        self.assertEqual(self.rows("SELECT status FROM equipment WHERE id=3"), [("Limited",)])

    def test_equipment_with_only_closed_issues_returns_to_operational(self):
        self.execute("UPDATE equipment SET status='Under Repair' WHERE id=1")
        self.execute("UPDATE issues SET status='Closed' WHERE equipment_id=1")
        response = self.post("/issues/update/1", {"status": "Reported"})
        self.assertEqual(response.status_code, 302)
        # The other linked issue remains Under Repair, so synchronization retains repair status.
        self.assertEqual(self.rows("SELECT status FROM equipment WHERE id=1"), [("Under Repair",)])
        self.execute("UPDATE issues SET status='Closed' WHERE equipment_id=1")
        self.assertEqual(self.post("/issues/update/1", {"status": "Closed"}).status_code, 302)
        self.assertEqual(self.rows("SELECT status FROM equipment WHERE id=1"), [("Operational",)])

    def test_equipment_with_no_linked_issues_returns_to_operational(self):
        self.execute("UPDATE equipment SET status='Under Repair' WHERE id=2")
        self.execute("DELETE FROM issues WHERE equipment_id=2")
        self.assertEqual(self.post("/issues/report", {"equipment_id": "1", "description": "unrelated"}).status_code, 302)
        self.assertEqual(self.rows("SELECT status FROM equipment WHERE id=2"), [("Under Repair",)])
        # A route operation on an equipment item with no linked issues recalculates it.
        response = self.post("/equipment/edit/2", {"asset_code": "E-2", "name": "Two", "room": "R2", "condition": "Good", "status": "Under Repair"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.rows("SELECT status FROM equipment WHERE id=2"), [("Operational",)])


if __name__ == "__main__":
    unittest.main()
