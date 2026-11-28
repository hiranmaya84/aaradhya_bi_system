"""Local-machine Administrator recovery CLI for Aaradhya Continuous BI System."""

from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.auth import recover_administrator_local
from core.database import get_app_paths, init_db


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Local-machine Administrator recovery tool (requires direct host access)."
    )
    parser.add_argument("--username", required=True, help="Administrator username to restore or create")
    parser.add_argument("--display-name", default="Administrator", help="Display name")
    args = parser.parse_args()

    pw = getpass.getpass("New Administrator password (12-128 chars): ")
    pw_confirm = getpass.getpass("Confirm password: ")

    paths = get_app_paths(PROJECT_ROOT)
    con = init_db(paths["db_path"], paths["data_dir"], paths["archive_dir"], paths["backup_dir"])
    try:
        uid = recover_administrator_local(
            con,
            username=args.username,
            display_name=args.display_name,
            password=pw,
            password_confirmation=pw_confirm,
            local_machine_confirmed=True,
        )
        print(f"Administrator '{args.username.strip().lower()}' (id={uid}) restored and audited.")
        return 0
    finally:
        con.close()


if __name__ == "__main__":
    raise SystemExit(main())
