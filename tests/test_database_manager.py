import sqlite3
import json
import tempfile
import unittest
from pathlib import Path

from database_manager import create_backup, migrate_database, restore_backup


class DatabaseManagerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def connect(self, path):
        return sqlite3.connect(path)

    def counts(self, path):
        db = self.connect(path)
        try:
            names = {r[0] for r in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )}
            return tuple(
                db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                if table in names else 0
                for table in ("equipment", "issues", "repairs")
            )
        finally:
            db.close()

    def integrity(self, path):
        db = self.connect(path)
        try:
            return db.execute("PRAGMA quick_check").fetchone()[0]
        finally:
            db.close()

    def test_fresh_migration_is_versioned_and_idempotent(self):
        database = self.root / "fresh.sqlite"
        version, backup = migrate_database(database)
        self.assertEqual((version, backup), (3, None))
        self.assertEqual(self.counts(database), (0, 0, 0))
        self.assertEqual(self.integrity(database), "ok")
        self.assertEqual(migrate_database(database), (3, None))

    def test_existing_records_are_backed_up_and_preserved_by_migration(self):
        database = self.root / "legacy.sqlite"
        db = self.connect(database)
        try:
            db.executescript("""
                CREATE TABLE equipment(id INTEGER PRIMARY KEY, asset_code TEXT,
                    name TEXT, room TEXT, condition TEXT, status TEXT);
                CREATE TABLE issues(id INTEGER PRIMARY KEY, equipment_id INTEGER,
                    problem TEXT, status TEXT, reported_at TEXT);
                CREATE TABLE repairs(id INTEGER PRIMARY KEY, issue_id INTEGER UNIQUE,
                    notes TEXT);
                INSERT INTO equipment VALUES (1, 'A-1', 'Asset', 'Room 1', 'Good', 'Operational');
                INSERT INTO issues VALUES (1, 1, 'Issue', 'Resolved', '2026-01-01');
                INSERT INTO repairs VALUES (1, 1, 'legacy note');
            """)
            db.commit()
        finally:
            db.close()

        before = self.counts(database)
        version, backup = migrate_database(database)
        after = self.counts(database)
        report = {
            "before_counts": before,
            "after_counts": after,
            "backup_counts": self.counts(backup),
            "database_integrity": self.integrity(database),
            "backup_integrity": self.integrity(backup),
        }
        self.assertEqual(version, 3)
        self.assertEqual(self.counts(database), (1, 1, 1))
        self.assertIsNotNone(backup)
        self.assertEqual(report["before_counts"], (1, 1, 1))
        self.assertEqual(report["after_counts"], report["before_counts"])
        self.assertEqual(report["backup_counts"], report["before_counts"])
        self.assertEqual(report["database_integrity"], "ok")
        self.assertEqual(report["backup_integrity"], "ok")
        db = self.connect(database)
        try:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM repair_events").fetchone()[0], 1)
        finally:
            db.close()
        db = self.connect(database)
        try:
            self.assertEqual(db.execute(
                "SELECT issue_id, notes, repair_notes FROM repairs"
            ).fetchone(), (1, "legacy note", "legacy note"))
        finally:
            db.close()

    def test_unsupported_legacy_layout_is_backed_up_and_unchanged(self):
        database = self.root / "unsupported.sqlite"
        db = self.connect(database)
        try:
            db.execute("CREATE TABLE repairs(id INTEGER PRIMARY KEY, notes TEXT)")
            db.execute("INSERT INTO repairs VALUES (4, 'keep')")
            db.commit()
        finally:
            db.close()
        before = self.counts(database)
        with self.assertRaisesRegex(RuntimeError, "required issue_id column is missing"):
            migrate_database(database)
        self.assertEqual(self.counts(database), before)
        self.assertEqual(self.integrity(database), "ok")
        db = self.connect(database)
        try:
            self.assertEqual(db.execute("SELECT id, notes FROM repairs").fetchone(), (4, "keep"))
            self.assertIsNone(db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='equipment'"
            ).fetchone())
        finally:
            db.close()

    def test_backup_refuses_overwrite_and_restore_preserves_current_target(self):
        database = self.root / "source.sqlite"
        backup = self.root / "manual.backup"
        target = self.root / "target.sqlite"
        version, _ = migrate_database(database)
        db = self.connect(database)
        try:
            db.execute("INSERT INTO equipment(asset_code, name, room) VALUES ('B-1', 'Saved', 'Room')")
            db.commit()
        finally:
            db.close()
        create_backup(database, backup)
        with self.assertRaises(FileExistsError):
            create_backup(database, backup)

        version, _ = migrate_database(target)
        db = self.connect(target)
        try:
            db.execute("INSERT INTO equipment(asset_code, name, room) VALUES ('T-1', 'Current', 'Room')")
            db.commit()
        finally:
            db.close()
        before_restore = self.counts(target)
        pre_restore = restore_backup(backup, target)
        self.assertIsNotNone(pre_restore)
        self.assertEqual(self.counts(target), (1, 0, 0))
        self.assertEqual(self.counts(pre_restore), before_restore)
        self.assertEqual(self.integrity(target), "ok")

    def test_backup_and_restore_reject_same_path(self):
        database = self.root / "same.sqlite"
        migrate_database(database)
        with self.assertRaisesRegex(ValueError, "must differ"):
            create_backup(database, database)
        with self.assertRaisesRegex(ValueError, "must differ"):
            restore_backup(database, database)

    def test_invalid_restore_source_leaves_target_unchanged(self):
        target = self.root / "target.sqlite"
        corrupt = self.root / "not-a-database.backup"
        migrate_database(target)
        db = self.connect(target)
        try:
            db.execute("INSERT INTO equipment(asset_code, name, room) VALUES ('KEEP', 'Keep', 'Room')")
            db.commit()
        finally:
            db.close()
        before = self.counts(target)
        corrupt.write_bytes(b"not a sqlite database")
        with self.assertRaises(sqlite3.DatabaseError):
            restore_backup(corrupt, target)
        self.assertEqual(self.counts(target), before)
        self.assertEqual(self.integrity(target), "ok")

    def test_orphan_legacy_repair_is_quarantined_without_losing_original(self):
        database = self.root / "orphan.sqlite"
        db = self.connect(database)
        try:
            db.executescript("""
                CREATE TABLE equipment(id INTEGER PRIMARY KEY, asset_code TEXT, name TEXT, room TEXT, condition TEXT, status TEXT);
                CREATE TABLE issues(id INTEGER PRIMARY KEY, equipment_id INTEGER, problem TEXT, status TEXT, reported_at TEXT);
                CREATE TABLE repairs(id INTEGER PRIMARY KEY, issue_id INTEGER, notes TEXT);
                INSERT INTO equipment VALUES (1,'A-1','Asset','Room','Good','Operational');
                INSERT INTO repairs VALUES (3,99,'preserve orphan');
            """)
            db.commit()
        finally:
            db.close()
        version, backup = migrate_database(database)
        self.assertEqual(version, 3)
        self.assertIsNotNone(backup)
        db = self.connect(database)
        try:
            self.assertEqual(db.execute("SELECT id, issue_id, notes FROM repairs").fetchone(), (3, 99, "preserve orphan"))
            quarantined = db.execute("""SELECT source_repair_id, issue_id,
                original_record_json, reason FROM legacy_repair_quarantine""").fetchone()
            self.assertEqual(quarantined[0:2], (3, 99))
            preserved = json.loads(quarantined[2])
            self.assertEqual(preserved["notes"], "preserve orphan")
            self.assertEqual(preserved["repair_notes"], "preserve orphan")
            self.assertEqual(preserved["issue_id"], 99)
            self.assertIn("manual review", quarantined[3])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM repair_events").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM legacy_repair_quarantine").fetchone()[0], 1)
        finally:
            db.close()
        self.assertEqual(self.integrity(database), "ok")
        self.assertEqual(self.integrity(backup), "ok")


if __name__ == "__main__":
    unittest.main()
