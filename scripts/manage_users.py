"""Manage sign-in accounts from the terminal (uses .env, like the server).

    python scripts/manage_users.py list
    python scripts/manage_users.py set-password admin          # asks for the new password
    python scripts/manage_users.py token admin --days 30       # long-lived token for an MCP client

With DATA_BACKEND=csv, stop the API server first: it keeps its own copy of the
CSV files in memory and would not see the change (PostgreSQL has no such issue).
Tokens stop working when the account's password changes or it is deactivated.
"""

import argparse
import asyncio
import getpass
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import settings  # noqa: E402
from app.core.exceptions import AppError  # noqa: E402
from app.core.security import Actor, Role, Source  # noqa: E402
from app.schemas.user import PasswordReset  # noqa: E402
from app.services.container import build_services  # noqa: E402

CLI_ACTOR = Actor(user_id="cli", role=Role.ADMIN, source=Source.SYSTEM)


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="show all accounts")
    pw = sub.add_parser("set-password", help="set a new password for an account")
    pw.add_argument("username")
    tk = sub.add_parser("token", help="print an access token, e.g. for an MCP client")
    tk.add_argument("username")
    tk.add_argument("--days", type=int, default=30, choices=range(1, 366), metavar="1-365")
    args = parser.parse_args()

    services = build_services(settings)
    if args.command == "list":
        for u in await services.users.list(CLI_ACTOR):
            print(f"{u.user_id}  {u.username:<28} {u.role:<8} {u.teacher_id or '':<5} {u.status:<9} {u.full_name}")
        return 0

    user = await services.repos.users.first(username=args.username.strip().lower())
    if not user:
        print(f"No account with username {args.username!r}", file=sys.stderr)
        return 1
    try:
        if args.command == "set-password":
            first = getpass.getpass(f"New password for {user.username}: ")
            if first != getpass.getpass("Repeat it: "):
                print("The passwords do not match.", file=sys.stderr)
                return 1
            await services.users.reset_password(CLI_ACTOR, user.user_id, PasswordReset(new_password=first))
            print(f"Password changed for {user.username}. Existing sessions are signed out.")
        else:
            token = services.auth.issue(user, timedelta(days=args.days))
            print(f"# {user.username} ({user.role}), valid until {token.expires_at:%d %b %Y %H:%M} UTC", file=sys.stderr)
            print(token.access_token)
    except AppError as exc:
        print(exc.message, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
