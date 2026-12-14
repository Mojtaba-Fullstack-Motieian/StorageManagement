#!/usr/bin/env python
"""ابزار خط فرمان جنگو برای پروژه انبار."""
import os
import sys


def main():
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    try:
        from django.core.management import execute_from_command_line
    except ImportError as exc:  # pragma: no cover
        raise ImportError(
            "جنگو پیدا نشد. ابتدا محیط مجازی را فعال و وابستگی‌ها را نصب کنید."
        ) from exc
    execute_from_command_line(sys.argv)


if __name__ == "__main__":
    main()
