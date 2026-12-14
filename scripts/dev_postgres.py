"""ابزار خط فرمان برای PostgreSQL محلی همراه پروژه.

نمونه استفاده:
    python scripts/dev_postgres.py start --write-env
    python scripts/dev_postgres.py stop
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))
sys.path.insert(0, str(BASE_DIR / "scripts"))

from pg_local import (  # noqa: E402
    DEFAULT_PGDATA,
    enable_utf8_output,
    ensure_database,
    start_server,
)

DEFAULT_DB = "warehouse"

enable_utf8_output()


def command_start(args):
    server = start_server(Path(args.pgdata), persistent=True)
    uri = ensure_database(server, args.db)
    print(f"DATABASE_URL={uri}")
    if args.write_env:
        env_path = BASE_DIR / ".env"
        existing = env_path.read_text(encoding="utf-8") if env_path.exists() else ""
        lines = [
            line
            for line in existing.splitlines()
            if not line.strip().startswith("DATABASE_URL=")
        ]
        lines.append(f"DATABASE_URL={uri}")
        env_path.write_text("\n".join(lines).strip() + "\n", encoding="utf-8")
        print(f"فایل {env_path.name} با آدرس پایگاه‌داده به‌روزرسانی شد.")
    return 0


def command_uri(args):
    server = start_server(Path(args.pgdata), persistent=True)
    print(ensure_database(server, args.db))
    return 0


def command_stop(args):
    import pgserver

    server = pgserver.get_server(Path(args.pgdata), cleanup_mode=None)
    if server.get_pid() is None:
        print("سروری در حال اجرا نیست.")
        return 0
    server.cleanup()
    print("سرور متوقف شد.")
    return 0


def main():
    parser = argparse.ArgumentParser(description="PostgreSQL محلی پروژه")
    parser.add_argument("--pgdata", default=str(DEFAULT_PGDATA))
    parser.add_argument("--db", default=DEFAULT_DB)
    subparsers = parser.add_subparsers(dest="command", required=True)

    start_parser = subparsers.add_parser("start", help="راه‌اندازی سرور و ساخت پایگاه‌داده")
    start_parser.add_argument(
        "--write-env", action="store_true", help="نوشتن DATABASE_URL در فایل .env"
    )
    start_parser.set_defaults(func=command_start)

    uri_parser = subparsers.add_parser("uri", help="فقط چاپ آدرس اتصال")
    uri_parser.set_defaults(func=command_uri)

    stop_parser = subparsers.add_parser("stop", help="توقف سرور")
    stop_parser.set_defaults(func=command_stop)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
