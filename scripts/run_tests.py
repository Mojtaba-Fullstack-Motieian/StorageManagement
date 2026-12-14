"""اجرای تست‌ها روی یک PostgreSQL واقعی.

نمونه استفاده:
    python scripts/run_tests.py inventory.tests
    python scripts/run_tests.py            # همه تست‌ها
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))
sys.path.insert(0, str(BASE_DIR / "scripts"))

from pg_local import (  # noqa: E402
    TEST_PGDATA,
    enable_utf8_output,
    ensure_database,
    start_server,
)

enable_utf8_output()


def main() -> int:
    server = start_server(TEST_PGDATA, persistent=False)
    uri = ensure_database(server, "warehouse_test")

    env = os.environ.copy()
    env["DATABASE_URL"] = uri
    env.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

    print(f"اجرای تست‌ها روی PostgreSQL: {uri}")
    command = [sys.executable, "manage.py", "test", "-v", "2"] + sys.argv[1:]
    result = subprocess.run(command, cwd=str(BASE_DIR), env=env)

    try:
        server.cleanup()
    except Exception as exc:  # pragma: no cover - فقط گزارش
        print(f"هشدار در توقف سرور تست: {exc}")
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
