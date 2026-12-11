import os
import sqlite3
import tempfile
import unittest

os.environ.setdefault("LABPULSE_SECRET_KEY", "test-only-key")
import app as labpulse
from tests.test_support import login_client, prepare_user


class IssueLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "lifecycle.sqlite")
        self.original_database = labpulse.DATABASE
        labpulse.DATABASE = self.path
        db = sqlite3.connect(self.path)
        try:
            db.executescript("""
                CREATE TABLE equipment(id INTEGER PRIMARY KEY, asset_code TEXT, name TEXT, room TEXT, condition TEXT, status TEXT);
                CREATE TABLE issues(id INTEGER PRIMARY KEY, equipment_id INTEGER, problem TEXT, status TEXT, reported_at TEXT DEFAULT CURRENT_TIMESTAMP);
                CREATE TABLE repairs(id INTEGER PRIMARY KEY, issue_id INTEGER UNIQUE, technician TEXT, repair_action TEXT, repair_notes TEXT, started_at TEXT, resolved_at TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP, updated_at TEXT DEFAULT CURRENT_TIMESTAMP);
                INSERT INTO equipment VALUES (1,'T-1','Test','Room','Good','Operational');
                INSERT INTO issues(id,equipment_id,problem,status) VALUES (1,1,'Test issue','Resolved');
            """)
            db.commit()
        finally:
            db.close()
        prepare_user(self.path)
        self.client = labpulse.app.test_client()
        login_client(self.client)

    def tearDown(self):
        labpulse.DATABASE = self.original_database

    def execute(self, sql, parameters=()):
        db = sqlite3.connect(self.path)
        try:
            result = db.execute(sql, parameters)
            db.commit()
            return result.rowcount
        finally:
            db.close()

    def post_with_csrf(self, url, data):
        with self.client.session_transaction() as session:
            token = session.setdefault("csrf_token", "lifecycle-test-token")
        return self.client.post(url, data={**data, "csrf_token": token})

    def status(self):
        db = sqlite3.connect(self.path)
        try:
            return db.execute("SELECT status FROM issues WHERE id=1").fetchone()[0], db.execute("SELECT status FROM equipment WHERE id=1").fetchone()[0]
        finally:
            db.close()

    def test_quick_route_reopens_resolved_and_closed_issue(self):
        for closed in ("Resolved", "Closed"):
            self.execute("UPDATE issues SET status=? WHERE id=1", (closed,))
            self.execute("UPDATE equipment SET status='Operational' WHERE id=1")
            response = self.post_with_csrf('/issues/update/1', {"status": "Under Repair"})
            self.assertEqual(response.status_code, 302)
            self.assertEqual(self.status(), ("Under Repair", "Under Repair"))

    def test_repair_form_reopens_closed_issue_and_dashboard_counts(self):
        self.execute("UPDATE issues SET status='Closed' WHERE id=1")
        response = self.post_with_csrf('/issues/repair/1', {"technician":"QA", "repair_action":"Inspect", "repair_notes":"", "started_at":"", "resolved_at":"", "status":"Reported"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.status(), ("Reported", "Operational"))
        dashboard = self.client.get('/')
        self.assertEqual(dashboard.status_code, 200)
        self.assertIn(b'Open Reports', dashboard.data)

    def test_closed_issue_rejects_invalid_transition(self):
        self.execute("UPDATE issues SET status='Closed' WHERE id=1")
        self.post_with_csrf('/issues/update/1', {"status":"Resolved"})
        self.assertEqual(self.status()[0], "Closed")


if __name__ == '__main__':
    unittest.main()
