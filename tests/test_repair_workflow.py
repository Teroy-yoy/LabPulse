import os
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("LABPULSE_SECRET_KEY", "test-only-key")
import app as labpulse
from tests.test_support import login_client, prepare_user


PROJECT = Path(__file__).resolve().parents[1]
INIT_SCRIPT = PROJECT / "init_db.py"
DB_MANAGER = PROJECT / "database_manager.py"
PYTHON = PROJECT / ".venv" / "Scripts" / "python.exe"


class RepairRouteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "route.sqlite")
        self.original_database = labpulse.DATABASE
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self._restore_database)
        labpulse.DATABASE = self.path
        db = sqlite3.connect(self.path)
        try:
            db.executescript("""
                CREATE TABLE equipment(id INTEGER PRIMARY KEY, asset_code TEXT, name TEXT, room TEXT, condition TEXT, status TEXT);
                CREATE TABLE issues(id INTEGER PRIMARY KEY, equipment_id INTEGER, problem TEXT, status TEXT, reported_at TEXT DEFAULT CURRENT_TIMESTAMP);
                CREATE TABLE repairs(id INTEGER PRIMARY KEY, issue_id INTEGER UNIQUE, technician TEXT, repair_action TEXT, repair_notes TEXT, started_at TEXT, resolved_at TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP, updated_at TEXT DEFAULT CURRENT_TIMESTAMP);
                INSERT INTO equipment VALUES (1,'T-1','Test','Room','Good','Operational');
                INSERT INTO issues(id,equipment_id,problem,status) VALUES (1,1,'Test issue','Reported');
            """)
        finally:
            db.close()
        prepare_user(self.path)
        self.client = labpulse.app.test_client()
        login_client(self.client)

    def _restore_database(self):
        labpulse.DATABASE = self.original_database

    def post(self, **values):
        with self.client.session_transaction() as session:
            token = session.setdefault("csrf_token", "repair-test-token")
        return self.client.post("/issues/repair/1", data={**values, "csrf_token": token})

    def repair_count(self):
        db = sqlite3.connect(self.path)
        try:
            return db.execute("SELECT COUNT(*) FROM repair_events").fetchone()[0]
        finally:
            db.close()

    def assert_rejected(self, **values):
        response = self.post(**values)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.repair_count(), 0)

    def valid(self):
        return {"technician": "QA", "repair_action": "Inspect", "repair_notes": "", "started_at": "", "resolved_at": "", "status": "Under Repair"}

    def test_missing_technician_rejected(self):
        data = self.valid(); data["technician"] = ""
        self.assert_rejected(**data)

    def test_missing_repair_action_rejected(self):
        data = self.valid(); data["repair_action"] = ""
        self.assert_rejected(**data)

    def test_maximum_field_lengths_are_accepted(self):
        data = self.valid(); data.update(technician="T" * 100, repair_action="A" * 1000, repair_notes="N" * 2000)
        self.assertEqual(self.post(**data).status_code, 302)
        self.assertEqual(self.repair_count(), 1)

    def test_field_lengths_over_limits_rejected(self):
        for field, value in (("technician", "T" * 101), ("repair_action", "A" * 1001), ("repair_notes", "N" * 2001)):
            with self.subTest(field=field):
                data = self.valid(); data[field] = value
                self.assert_rejected(**data)

    def test_invalid_date_time_rejected(self):
        data = self.valid(); data["started_at"] = "not-a-date"
        self.assert_rejected(**data)

    def test_resolved_without_start_rejected(self):
        data = self.valid(); data["resolved_at"] = "2026-01-01T12:00"
        self.assert_rejected(**data)

    def test_resolved_before_start_rejected(self):
        data = self.valid(); data.update(started_at="2026-01-02T12:00", resolved_at="2026-01-01T12:00")
        self.assert_rejected(**data)

    def test_valid_submission_after_initialization(self):
        data = self.valid(); data.update(started_at="2026-01-01T10:00", resolved_at="2026-01-01T11:00", status="Resolved")
        self.assertEqual(self.post(**data).status_code, 302)
        self.assertEqual(self.repair_count(), 1)
        db = sqlite3.connect(self.path)
        try:
            self.assertEqual(db.execute("SELECT status FROM issues WHERE id=1").fetchone()[0], "Resolved")
            self.assertEqual(db.execute("SELECT technician, repair_action, started_at, resolved_at FROM repair_events").fetchone(), ("QA", "Inspect", "2026-01-01T10:00", "2026-01-01T11:00"))
        finally:
            db.close()

    def test_repeated_submission_appends_repair_events(self):
        first = self.valid(); first["repair_action"] = "Initial inspection"
        second = self.valid(); second["repair_action"] = "Replacement completed"
        self.assertEqual(self.post(**first).status_code, 302)
        self.assertEqual(self.post(**second).status_code, 302)
        db = sqlite3.connect(self.path)
        try:
            self.assertEqual(db.execute(
                "SELECT repair_action FROM repair_events ORDER BY id"
            ).fetchall(), [("Initial inspection",), ("Replacement completed",)])
            self.assertEqual(db.execute(
                "SELECT COUNT(*) FROM repairs"
            ).fetchone()[0], 0)
            self.assertEqual(db.execute(
                "SELECT created_by_user_id FROM repair_events ORDER BY id"
            ).fetchall(), [(1,), (1,)])
        finally:
            db.close()


class InitializerCompatibilityTests(unittest.TestCase):
    def run_initializer(self, create_fixture):
        tmp = tempfile.TemporaryDirectory()
        folder = Path(tmp.name)
        copied = folder / "init_db.py"
        shutil.copyfile(INIT_SCRIPT, copied)
        self.assertEqual(copied.read_bytes(), INIT_SCRIPT.read_bytes())
        shutil.copyfile(DB_MANAGER, folder / "database_manager.py")
        self.assertEqual((folder / "database_manager.py").read_bytes(), DB_MANAGER.read_bytes())
        database = folder / "labpulse.db"
        if create_fixture:
            db = sqlite3.connect(database)
            try:
                create_fixture(db)
            finally:
                db.close()
        result = subprocess.run(
            [str(PYTHON), str(copied), "--database", str(database)],
            capture_output=True, text=True
        )
        return result, database, tmp

    def test_fresh_database_creates_repairs_table(self):
        result, database, tmp = self.run_initializer(None)
        self.addCleanup(tmp.cleanup)
        self.assertEqual(result.returncode, 0, result.stderr)
        db = sqlite3.connect(database)
        try:
            cols = {row[1] for row in db.execute("PRAGMA table_info(repairs)")}
        finally:
            db.close()
        self.assertTrue({"issue_id", "technician", "repair_action", "repair_notes", "started_at", "resolved_at"}.issubset(cols))

    def test_missing_supported_columns_are_added_and_data_preserved(self):
        def fixture(db):
            db.executescript("""
                CREATE TABLE equipment(id INTEGER PRIMARY KEY, asset_code TEXT, name TEXT, room TEXT, condition TEXT, status TEXT);
                CREATE TABLE issues(id INTEGER PRIMARY KEY, equipment_id INTEGER, problem TEXT, status TEXT, reported_at TEXT);
                INSERT INTO equipment VALUES (1,'A-42','Asset','Room','Good','Operational');
                INSERT INTO issues VALUES (42,1,'Legacy issue','Resolved','2026-01-01');
                CREATE TABLE repairs(id INTEGER PRIMARY KEY, issue_id INTEGER UNIQUE, notes TEXT);
                INSERT INTO repairs VALUES (7,42,'retain me');
            """)
        result, database, tmp = self.run_initializer(fixture)
        self.addCleanup(tmp.cleanup)
        self.assertEqual(result.returncode, 0, result.stderr)
        db = sqlite3.connect(database)
        try:
            row = db.execute("SELECT id, issue_id, notes, repair_notes FROM repairs").fetchone()
            cols = {r[1] for r in db.execute("PRAGMA table_info(repairs)")}
        finally:
            db.close()
        self.assertEqual(row, (7, 42, "retain me", "retain me"))
        self.assertTrue({"technician", "repair_action", "started_at", "resolved_at", "created_at", "updated_at"}.issubset(cols))

    def test_existing_repair_notes_are_not_overwritten_by_legacy_notes(self):
        def fixture(db):
            db.executescript("""
                CREATE TABLE equipment(id INTEGER PRIMARY KEY, asset_code TEXT, name TEXT, room TEXT, condition TEXT, status TEXT);
                CREATE TABLE issues(id INTEGER PRIMARY KEY, equipment_id INTEGER, problem TEXT, status TEXT, reported_at TEXT);
                INSERT INTO equipment VALUES (1,'A-1','Asset','Room','Good','Operational');
                INSERT INTO issues VALUES (1,1,'Issue','Resolved','2026-01-01');
                CREATE TABLE repairs(id INTEGER PRIMARY KEY, issue_id INTEGER UNIQUE, notes TEXT, repair_notes TEXT);
                INSERT INTO repairs VALUES (1,1,'legacy','current');
            """)
        result, database, tmp = self.run_initializer(fixture)
        self.addCleanup(tmp.cleanup)
        self.assertEqual(result.returncode, 0, result.stderr)
        db = sqlite3.connect(database)
        try:
            self.assertEqual(db.execute("SELECT notes, repair_notes FROM repairs").fetchone(), ("legacy", "current"))
        finally:
            db.close()

    def test_unsupported_layout_missing_issue_id_fails_without_data_loss(self):
        def fixture(db):
            db.executescript("CREATE TABLE repairs(id INTEGER PRIMARY KEY, technician TEXT, notes TEXT); INSERT INTO repairs VALUES (9,'QA','preserve');")
        result, database, tmp = self.run_initializer(fixture)
        self.addCleanup(tmp.cleanup)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("required issue_id column is missing", result.stderr)
        db = sqlite3.connect(database)
        try:
            self.assertEqual(db.execute("SELECT id, notes FROM repairs").fetchone(), (9, "preserve"))
            columns = {row[1] for row in db.execute("PRAGMA table_info(repairs)")}
            self.assertNotIn("issue_id", columns)
            self.assertNotIn("repair_action", columns)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
