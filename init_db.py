"""Backward-compatible entry point for explicit database initialization."""

import argparse
from pathlib import Path

from database_manager import migrate_database


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Initialize or migrate a LabPulse SQLite database safely."
    )
    parser.add_argument(
        "--database", required=True, type=Path,
        help="Exact database file to initialize or migrate; never inferred.",
    )
    args = parser.parse_args()
    version, backup = migrate_database(args.database)
    print(f"LabPulse database initialized at schema version {version}.")
    if backup:
        print(f"Pre-migration backup: {backup}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
