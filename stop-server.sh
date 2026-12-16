#!/usr/bin/env bash
# توقف کامل سامانه انبار روی اوبونتو/لینوکس (سرویس‌های Docker).
#
# استفاده:
#   bash stop-server.sh             # توقف کانتینرها؛ دادهٔ PostgreSQL باقی می‌ماند
#   bash stop-server.sh --volumes   # توقف و حذف کانتینرها همراه با حذف کامل داده (pgdata)
#   bash stop-server.sh -h          # راهنما
#
# این فایل فقط پوسته‌ای روی docker-down.sh است تا نام اسکریپت‌ها با نسخهٔ
# ویندوز (stop-server.bat) یکسان باشد. جزئیات در DOCKER.md آمده است.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec bash "$here/docker-down.sh" "$@"
