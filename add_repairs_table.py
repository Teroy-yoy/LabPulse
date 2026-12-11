"""Compatibility entry point; use init_db.py for all schema migrations."""

import argparse
from pathlib import Path

from database_manager import migrate_database


def create_repairs_table(database: str | Path) -> None:
    version, backup = migrate_database(database)
    print(f"Database is at schema version {version}; repair schema is ready.")
    if backup:
        print(f"Pre-migration backup: {backup}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True, type=Path)
    create_repairs_table(parser.parse_args().database)
