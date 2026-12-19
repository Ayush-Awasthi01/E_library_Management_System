"""Create a portable PostgreSQL archive without putting its password in process arguments."""

import argparse
import os
import shutil
import subprocess
import sys
from datetime import datetime
from getpass import getpass
from pathlib import Path

from psycopg.conninfo import conninfo_to_dict

from config import ROOT, settings


def program(name):
    exe = shutil.which(name)
    if exe:
        return exe
    root = Path(os.getenv("ProgramFiles", r"C:\Program Files")) / "PostgreSQL"
    for path in sorted(root.glob(f"*/bin/{name}.exe"), reverse=True):
        return str(path)
    sys.exit(f"Install the PostgreSQL command line tools or add {name} to PATH.")


def backup(url, folder):
    opts = conninfo_to_dict(url)
    if not opts.get("dbname") or not opts.get("host"):
        sys.exit("Specify a PostgreSQL URL including host and database name.")
    env = os.environ.copy()
    for key in ("host", "port", "user", "password", "sslmode", "channel_binding", "sslrootcert"):
        if key in opts:
            env["PG" + key.upper()] = opts[key]
    env["PGDATABASE"] = opts["dbname"]
    env["PGCONNECT_TIMEOUT"] = "12"
    folder.mkdir(exist_ok=True, parents=True)
    dest = folder / f"library-{datetime.now():%Y%m%d-%H%M%S-%f}.dump"
    tmp = dest.with_suffix(".partial")
    dump, restore = program("pg_dump"), program("pg_restore")
    subprocess.run(
        [dump, "--no-password", "--format=custom", "--no-owner", "--no-acl", "--file", str(tmp)],
        check=True,
        env=env,
    )
    listing = subprocess.check_output([restore, "--list", str(tmp)], env=env)
    for table in (b"users", b"transactions", b"books"):
        if b"TABLE DATA public " + table + b" " not in listing:
            sys.exit("Unexpected database structure. Check the target before using this archive.")
    tmp.rename(dest)
    return dest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--remote", action="store_true", help="Prompt for the direct database URL without saving it"
    )
    args = parser.parse_args()
    url = (
        getpass("Direct PostgreSQL connection URL: ") if args.remote else settings()["DATABASE_URL"]
    )
    if not url:
        sys.exit("No database selected. Configure .env or use --remote.")
    try:
        print("Verified archive contents:", backup(url, ROOT / "instance" / "backups"))
    except (ValueError, subprocess.CalledProcessError):
        sys.exit("Backup failed. Check connection settings, PostgreSQL tools and permissions.")
