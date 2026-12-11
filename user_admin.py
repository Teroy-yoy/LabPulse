"""Create and manage LabPulse accounts without password arguments in shell history."""

import argparse
import getpass
import sqlite3
from pathlib import Path

from werkzeug.security import generate_password_hash


ROLES = ("admin", "technician", "viewer")


def create_user(database: str | Path, username: str, role: str, password: str) -> int:
    username = username.strip()
    if not username or len(username) > 80:
        raise ValueError("Username must contain 1 to 80 characters.")
    if role not in ROLES:
        raise ValueError("Role must be admin, technician, or viewer.")
    if len(password) < 12:
        raise ValueError("Password must contain at least 12 characters.")
    db = sqlite3.connect(database)
    try:
        count = db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        if count == 0 and role != "admin":
            raise ValueError("The first account must have the admin role.")
        cursor = db.execute(
            "INSERT INTO users(username, password_hash, role) VALUES (?, ?, ?)",
            (username, generate_password_hash(password), role),
        )
        db.commit()
        return cursor.lastrowid
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def set_user_active(database: str | Path, username: str, active: bool) -> None:
    db = sqlite3.connect(database)
    try:
        user = db.execute(
            "SELECT id, role, active FROM users WHERE username = ? COLLATE NOCASE",
            (username.strip(),),
        ).fetchone()
        if user is None:
            raise ValueError("User not found.")
        if not active and user[1] == "admin" and user[2]:
            active_admins = db.execute(
                "SELECT COUNT(*) FROM users WHERE role='admin' AND active=1"
            ).fetchone()[0]
            if active_admins <= 1:
                raise ValueError("Cannot deactivate the last active administrator.")
        db.execute("UPDATE users SET active = ? WHERE id = ?", (int(active), user[0]))
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def set_user_role(database: str | Path, username: str, role: str) -> None:
    if role not in ROLES:
        raise ValueError("Role must be admin, technician, or viewer.")
    db = sqlite3.connect(database)
    try:
        user = db.execute(
            "SELECT id, role, active FROM users WHERE username = ? COLLATE NOCASE",
            (username.strip(),),
        ).fetchone()
        if user is None:
            raise ValueError("User not found.")
        if user[2] and user[1] == "admin" and role != "admin":
            active_admins = db.execute(
                "SELECT COUNT(*) FROM users WHERE role='admin' AND active=1"
            ).fetchone()[0]
            if active_admins <= 1:
                raise ValueError("Cannot demote the last active administrator.")
        db.execute("UPDATE users SET role = ? WHERE id = ?", (role, user[0]))
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def set_user_password(database: str | Path, username: str, password: str) -> None:
    if len(password) < 12:
        raise ValueError("Password must contain at least 12 characters.")
    db = sqlite3.connect(database)
    try:
        cursor = db.execute(
            "UPDATE users SET password_hash = ? WHERE username = ? COLLATE NOCASE",
            (generate_password_hash(password), username.strip()),
        )
        if cursor.rowcount != 1:
            raise ValueError("User not found.")
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True, type=Path)
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("create")
    add.add_argument("--username", required=True)
    add.add_argument("--role", choices=ROLES, required=True)
    active = commands.add_parser("set-active")
    active.add_argument("--username", required=True)
    active.add_argument("--active", choices=("yes", "no"), required=True)
    role = commands.add_parser("set-role")
    role.add_argument("--username", required=True)
    role.add_argument("--role", choices=ROLES, required=True)
    password_command = commands.add_parser("set-password")
    password_command.add_argument("--username", required=True)
    args = parser.parse_args()
    if args.command == "create":
        password = getpass.getpass("New password (12+ characters): ")
        confirmation = getpass.getpass("Confirm password: ")
        if password != confirmation:
            parser.error("Passwords do not match.")
        create_user(args.database, args.username, args.role, password)
        print("User created.")
    elif args.command == "set-active":
        set_user_active(args.database, args.username, args.active == "yes")
        print("User status updated.")
    elif args.command == "set-role":
        set_user_role(args.database, args.username, args.role)
        print("User role updated.")
    else:
        password = getpass.getpass("New password (12+ characters): ")
        confirmation = getpass.getpass("Confirm password: ")
        if password != confirmation:
            parser.error("Passwords do not match.")
        set_user_password(args.database, args.username, password)
        print("Password updated.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
