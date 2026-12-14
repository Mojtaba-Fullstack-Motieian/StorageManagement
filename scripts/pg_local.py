"""بالا آوردن یک نمونه PostgreSQL محلی همراه پروژه (برای توسعه و تست).

این ماژول از بسته pgserver استفاده می‌کند و باینری‌های PostgreSQL را همراه
محیط مجازی اجرا می‌کند؛ بنابراین نیازی به نصب سرور جداگانه نیست.
در محیط عملیاتی، به‌جای این ابزار از سرور PostgreSQL واقعی و DATABASE_URL استفاده کنید.
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_PGDATA = BASE_DIR / ".pgdata"
TEST_PGDATA = BASE_DIR / ".pgdata_test"

if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))


def enable_utf8_output() -> None:
    """خروجی کنسول ویندوز را برای نمایش متن فارسی روی UTF-8 تنظیم می‌کند."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):  # pragma: no cover
            pass


import pgserver  # noqa: E402
import psycopg  # noqa: E402


def start_server(pgdata: Path = DEFAULT_PGDATA, persistent: bool = True):
    """راه‌اندازی سرور روی دایرکتوری داده مشخص.

    persistent=True یعنی سرور پس از پایان اسکریپت هم روشن می‌ماند.
    """
    pgdata = Path(pgdata)
    pgdata.mkdir(parents=True, exist_ok=True)
    ensure_timezone_data()
    return pgserver.get_server(pgdata, cleanup_mode=None if persistent else "stop")


def ensure_timezone_data() -> Path | None:
    """اطمینان از وجود داده مناطق زمانی برای PostgreSQL همراه پروژه.

    بسته pgserver دایرکتوری tzdata را همراه ندارد؛ بدون آن PostgreSQL نام
    مناطق زمانی مثل Asia/Tehran یا UTC را نمی‌شناسد و اتصال جنگو شکست می‌خورد.
    این تابع در صورت نیاز داده را از بسته پایتونی tzdata کپی می‌کند.
    """
    share = Path(pgserver.__file__).parent / "pginstall" / "share" / "postgresql"
    target = share / "timezone"
    if target.is_dir() and any(target.iterdir()):
        return target
    try:
        import tzdata
    except ImportError:  # pragma: no cover - فقط راهنمای نصب
        print(
            "هشدار: بسته tzdata نصب نیست؛ مناطق زمانی PostgreSQL تنظیم نشد. "
            "با دستور «pip install tzdata» آن را نصب کنید.",
            file=sys.stderr,
        )
        return None
    source = Path(tzdata.__file__).parent / "zoneinfo"
    share.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source, target, dirs_exist_ok=True)
    return target


def ensure_database(server, name: str) -> str:
    """ساخت پایگاه‌داده در صورت نبودن و بازگرداندن آدرس آن."""
    admin_uri = server.get_uri()
    with psycopg.connect(admin_uri, autocommit=True) as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1 FROM pg_database WHERE datname = %s", [name])
            if cursor.fetchone() is None:
                cursor.execute(f'CREATE DATABASE "{name}"')
    return server.get_uri(name)
