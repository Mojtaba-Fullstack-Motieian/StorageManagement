#!/usr/bin/env bash
# راه‌اندازی سامانه انبار روی اوبونتو/لینوکس با Docker.
#
# استفاده:
#   bash start-server.sh              # ساخت تصویر و بالا آوردن سرویس‌ها
#   bash start-server.sh --no-build   # بالا آوردن بدون build مجدد تصویر
#   bash start-server.sh -h           # راهنما
#
# این فایل فقط پوسته‌ای روی docker-up.sh است تا نام اسکریپت‌ها با نسخهٔ
# ویندوز (start-server.bat) یکسان باشد. جزئیات در DOCKER.md آمده است.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec bash "$here/docker-up.sh" "$@"
