# -*- coding: utf-8 -*-
"""Set the studio login password hash in .env.

Usage:
    .\\scripts\\python.ps1 scripts\\set_auth_password.py --password "your-password" --enable

Never pass a password on the command line in a shared shell; omit --password
and the script will prompt with getpass instead.
"""

from __future__ import annotations

import argparse
import getpass
import os
import re
import secrets
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from server.security import hash_password  # noqa: E402

ENV_PATH = os.path.join(ROOT, ".env")


def _upsert(text: str, key: str, value: str) -> str:
    pattern = re.compile(rf"^{re.escape(key)}=.*$", re.MULTILINE)
    line = f"{key}={value}"
    if pattern.search(text):
        return pattern.sub(line, text)
    if text and not text.endswith("\n"):
        text += "\n"
    return text + line + "\n"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--password", default=None)
    parser.add_argument("--enable", action="store_true", help="set STUDIO_AUTH_ENABLED=true")
    parser.add_argument("--username", default="studio")
    parser.add_argument("--env-file", default=ENV_PATH)
    args = parser.parse_args()

    password = args.password or getpass.getpass("Password: ")
    if len(password) < 8:
        print("password must be at least 8 characters", file=sys.stderr)
        return 2

    env_path = args.env_file
    if os.path.exists(env_path):
        with open(env_path, encoding="utf-8") as handle:
            text = handle.read()
    else:
        text = ""

    text = _upsert(text, "STUDIO_AUTH_PASSWORD_HASH", hash_password(password))
    text = _upsert(text, "STUDIO_AUTH_USERNAME", args.username)
    secret_match = re.search(r"^STUDIO_SESSION_SECRET=(.*)$", text, re.MULTILINE)
    current_secret = secret_match.group(1).strip() if secret_match else ""
    if current_secret in {"", "change-me-to-a-long-random-string", "dev-only-change-me"}:
        text = _upsert(text, "STUDIO_SESSION_SECRET", secrets.token_urlsafe(32))
    if args.enable:
        text = _upsert(text, "STUDIO_AUTH_ENABLED", "true")

    with open(env_path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    print(f"updated {env_path}; auth_enabled={args.enable}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
