"""Explicit, backup-first SQLite migration and recovery utilities."""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path


MIGRATIONS = (
    (1, "initial_labpulse_schema"),
    (2, "user_accounts_and_roles"),
    (3, "user_attribution_and_repair_events"),
)


def _connect(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def _integrity_check(path: Path) -> None:
    connection = sqlite3.connect(path)
    try:
        result = connection.execute("PRAGMA quick_check").fetchone()[0]
        if result != "ok":
            raise sqlite3.DatabaseError(f"SQLite integrity check failed: {result}")
    finally:
        connection.close()


def _backup_database(source: Path, destination: Path) -> None:
    if source.resolve() == destination.resolve():
        raise ValueError("Backup destination must differ from the database path.")
    if destination.exists():
        raise FileExistsError(f"Refusing to overwrite existing backup: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    _integrity_check(source)
    try:
        src, dst = sqlite3.connect(source), sqlite3.connect(destination)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        _integrity_check(destination)
    except Exception:
        destination.unlink(missing_ok=True)
        raise


def create_backup(database: str | Path, destination: str | Path) -> Path:
    """Create a validated SQLite online backup without replacing files."""
    source, target = Path(database), Path(destination)
    if not source.is_file():
        raise FileNotFoundError(f"Database does not exist: {source}")
    _backup_database(source, target)
    return target


def _schema_version(connection: sqlite3.Connection) -> int:
    exists = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
    ).fetchone()
    if not exists:
        return 0
    return connection.execute("SELECT COALESCE(MAX(version), 0) FROM schema_migrations").fetchone()[0]


def _initial_schema(connection: sqlite3.Connection) -> None:
    existing_repairs = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='repairs'"
    ).fetchone()
    if existing_repairs:
        columns = {row[1] for row in connection.execute("PRAGMA table_info(repairs)")}
        if "issue_id" not in columns:
            raise RuntimeError(
                "Unsupported repairs table: required issue_id column is missing; "
                "existing repair records were left unchanged."
            )

    connection.execute("""CREATE TABLE IF NOT EXISTS equipment (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        asset_code TEXT UNIQUE NOT NULL,
        name TEXT NOT NULL,
        room TEXT NOT NULL,
        condition TEXT NOT NULL DEFAULT 'Good',
        status TEXT NOT NULL DEFAULT 'Operational'
    )""")
    connection.execute("""CREATE TABLE IF NOT EXISTS issues (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        equipment_id INTEGER NOT NULL,
        problem TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'Reported',
        reported_at TEXT DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (equipment_id) REFERENCES equipment(id)
    )""")
    connection.execute("""CREATE TABLE IF NOT EXISTS repairs (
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
    )""")

    columns = {row[1] for row in connection.execute("PRAGMA table_info(repairs)")}
    additions = {
        "technician": "TEXT", "repair_action": "TEXT", "repair_notes": "TEXT",
        "started_at": "TEXT", "resolved_at": "TEXT", "created_at": "TEXT",
        "updated_at": "TEXT",
    }
    for name, kind in additions.items():
        if name not in columns:
            connection.execute(f'ALTER TABLE repairs ADD COLUMN "{name}" {kind}')
    if "notes" in columns and "repair_notes" not in columns:
        connection.execute("""UPDATE repairs SET repair_notes = notes
            WHERE repair_notes IS NULL OR repair_notes = ''""")


def _ensure_migration_table(connection: sqlite3.Connection) -> None:
    connection.execute("""CREATE TABLE IF NOT EXISTS schema_migrations (
        version INTEGER PRIMARY KEY,
        applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""")


def _create_users(connection: sqlite3.Connection) -> None:
    connection.execute("""CREATE TABLE users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT NOT NULL UNIQUE COLLATE NOCASE,
        password_hash TEXT NOT NULL,
        role TEXT NOT NULL CHECK(role IN ('admin', 'technician', 'viewer')),
        active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0, 1)),
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""")


def _add_attribution_and_repair_events(connection: sqlite3.Connection) -> None:
    for table, columns in (
        ("equipment", ("created_by_user_id", "updated_by_user_id")),
        ("issues", ("reported_by_user_id", "updated_by_user_id")),
    ):
        existing = {row[1] for row in connection.execute(f'PRAGMA table_info("{table}")')}
        for column in columns:
            if column not in existing:
                connection.execute(
                    f'ALTER TABLE "{table}" ADD COLUMN "{column}" INTEGER '
                    "REFERENCES users(id) ON DELETE SET NULL"
                )

    repair_columns = [row[1] for row in connection.execute("PRAGMA table_info(repairs)")]
    orphan_rows = connection.execute("""SELECT r.* FROM repairs r
        LEFT JOIN issues i ON i.id = r.issue_id
        WHERE r.issue_id IS NULL OR i.id IS NULL""").fetchall()
    connection.execute("""CREATE TABLE legacy_repair_quarantine (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        source_repair_id INTEGER,
        issue_id INTEGER,
        original_record_json TEXT NOT NULL,
        reason TEXT NOT NULL,
        quarantined_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""")
    for row in orphan_rows:
        original_record = {}
        for column, value in zip(repair_columns, row):
            original_record[column] = (
                {"binary_hex": value.hex()} if isinstance(value, bytes) else value
            )
        connection.execute("""INSERT INTO legacy_repair_quarantine
            (source_repair_id, issue_id, original_record_json, reason)
            VALUES (?, ?, ?, ?)""", (
                original_record.get("id"), original_record.get("issue_id"),
                json.dumps(original_record, ensure_ascii=False),
                "Legacy repair has no matching issue; relationship requires manual review.",
            ))

    connection.execute("""CREATE TABLE repair_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        issue_id INTEGER NOT NULL,
        technician TEXT,
        repair_action TEXT,
        repair_notes TEXT,
        started_at TEXT,
        resolved_at TEXT,
        created_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (issue_id) REFERENCES issues(id)
    )""")
    connection.execute("""INSERT INTO repair_events (
        id, issue_id, technician, repair_action, repair_notes, started_at,
        resolved_at, created_at
    ) SELECT r.id, r.issue_id, r.technician, r.repair_action, r.repair_notes, r.started_at,
        r.resolved_at, COALESCE(r.created_at, CURRENT_TIMESTAMP) FROM repairs r
        INNER JOIN issues i ON i.id = r.issue_id""")
    connection.execute("""CREATE TRIGGER repair_events_no_update
        BEFORE UPDATE ON repair_events BEGIN
            SELECT RAISE(ABORT, 'repair events are append-only');
        END""")
    connection.execute("""CREATE TRIGGER repair_events_no_delete
        BEFORE DELETE ON repair_events BEGIN
            SELECT RAISE(ABORT, 'repair events are append-only');
        END""")


def _migration_backup_path(database: Path, version: int) -> Path:
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return database.with_name(f"{database.name}.pre-migration-v{version}-{timestamp}.backup")


def migrate_database(database: str | Path) -> tuple[int, Path | None]:
    """Apply pending schema migrations, backing up an existing database first."""
    path = Path(database).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    is_existing = path.is_file() and path.stat().st_size > 0
    current = 0
    if is_existing:
        probe = sqlite3.connect(path)
        try:
            current = _schema_version(probe)
        finally:
            probe.close()
    pending = [migration for migration in MIGRATIONS if migration[0] > current]
    backup = None
    if pending and is_existing:
        backup = _migration_backup_path(path, pending[0][0])
        _backup_database(path, backup)

    connection = _connect(path)
    try:
        connection.execute("BEGIN IMMEDIATE")
        _ensure_migration_table(connection)
        current = connection.execute("SELECT COALESCE(MAX(version), 0) FROM schema_migrations").fetchone()[0]
        for version, name in MIGRATIONS:
            if version <= current:
                continue
            if version == 1:
                _initial_schema(connection)
            elif version == 2:
                _create_users(connection)
            elif version == 3:
                _add_attribution_and_repair_events(connection)
            else:
                raise RuntimeError(f"No migration implementation registered for version {version}.")
            connection.execute(
                "INSERT INTO schema_migrations(version) VALUES (?)",
                (version,),
            )
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
    _integrity_check(path)
    return _schema_version_for_path(path), backup


def _schema_version_for_path(path: Path) -> int:
    connection = sqlite3.connect(path)
    try:
        return _schema_version(connection)
    finally:
        connection.close()


def restore_backup(backup: str | Path, database: str | Path) -> Path | None:
    """Validate a backup, snapshot the current target, then atomically restore."""
    source, target = Path(backup).resolve(), Path(database).resolve()
    if source == target:
        raise ValueError("Restore source and database paths must differ.")
    if not source.is_file():
        raise FileNotFoundError(f"Backup does not exist: {source}")
    _integrity_check(source)
    target.parent.mkdir(parents=True, exist_ok=True)
    pre_restore = None
    if target.is_file() and target.stat().st_size > 0:
        pre_restore = _migration_backup_path(target, 0)
        _backup_database(target, pre_restore)
    fd, temporary_name = tempfile.mkstemp(prefix=".labpulse-restore-", suffix=".sqlite", dir=target.parent)
    os.close(fd)
    temporary = Path(temporary_name)
    try:
        src, dst = sqlite3.connect(source), sqlite3.connect(temporary)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        _integrity_check(temporary)
        os.replace(temporary, target)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
    return pre_restore


def main() -> int:
    parser = argparse.ArgumentParser(description="Manage a LabPulse SQLite database safely.")
    commands = parser.add_subparsers(dest="command", required=True)
    migrate = commands.add_parser("migrate", help="Apply versioned migrations (backs up existing DB first)")
    migrate.add_argument("--database", required=True, type=Path)
    backup = commands.add_parser("backup", help="Create a validated, non-overwriting backup")
    backup.add_argument("--database", required=True, type=Path)
    backup.add_argument("--output", required=True, type=Path)
    restore = commands.add_parser("restore", help="Restore a backup (preserves current target first)")
    restore.add_argument("--backup", required=True, type=Path)
    restore.add_argument("--database", required=True, type=Path)
    args = parser.parse_args()
    if args.command == "migrate":
        version, backup_path = migrate_database(args.database)
        print(f"Database schema is at version {version}.")
        if backup_path:
            print(f"Pre-migration backup: {backup_path}")
    elif args.command == "backup":
        print(f"Backup created: {create_backup(args.database, args.output)}")
    else:
        pre_restore = restore_backup(args.backup, args.database)
        print("Backup restored successfully.")
        if pre_restore:
            print(f"Pre-restore backup: {pre_restore}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
