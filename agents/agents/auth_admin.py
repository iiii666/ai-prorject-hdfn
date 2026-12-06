"""Provision a shared-mode account from a trusted local administrator shell."""
import argparse
import getpass

from .auth import USERNAME, password_hash
from .db import Database
from .store import PgStore


def main():
    parser = argparse.ArgumentParser(description="Create an agent-lab account")
    parser.add_argument("action", choices=("create", "password", "disable", "enable"))
    parser.add_argument("username")
    parser.add_argument("--role", choices=("admin", "user"), default="user")
    args = parser.parse_args()
    if not USERNAME.fullmatch(args.username) or args.username == "local":
        parser.error("username must contain 1-64 letters, digits, _, . or - and cannot be local")
    encoded = None
    if args.action in ("create", "password"):
        first = getpass.getpass("Password (at least 12 characters): ")
        second = getpass.getpass("Repeat password: ")
        if first != second:
            parser.error("Passwords do not match")
        encoded = password_hash(first)
    db = Database.from_env()
    try:
        db.migrate()
        store = PgStore(db)
        if args.action == "create":
            store.auth_create_user(args.username, encoded, args.role)
        elif args.action == "password":
            store.auth_update_user(args.username, password_hash=encoded)
        else:
            store.auth_update_user(args.username, disabled=args.action == "disable")
    finally:
        db.close()
    print(f"Account updated: {args.username} ({args.action})")


if __name__ == "__main__":
    main()
