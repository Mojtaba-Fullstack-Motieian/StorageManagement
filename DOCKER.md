# اجرای سامانه با Docker

این پروژه با دو سرویس اجرا می‌شود:

| سرویس | تصویر | مسئولیت |
| --- | --- | --- |
| `db` | `postgres:16-alpine` | پایگاه‌داده؛ داده در حجم `pgdata` می‌ماند |
| `web` | ساخته‌شده از `Dockerfile` | Django + gunicorn + whitenoise روی پورت داخلی `8011` |

فایل‌های مرتبط: `Dockerfile`، `docker-compose.yml`، `docker/entrypoint.sh`،
`requirements-docker.txt`، `.dockerignore`، `.env.docker.example`،
`docker-up.bat`، `docker-down.bat`، `scripts/docker-up.ps1`،
`start-server.sh`، `stop-server.sh`، `docker-up.sh`، `docker-down.sh`، `.gitattributes`.

## پیش‌نیاز

- Docker Desktop روی ویندوز (با WSL2). بعد از نصب، Docker باید در حال اجرا باشد.
- بررسی: `docker version` و `docker compose version`

## اجرای سریع

```
docker-up.bat
```

این اسکریپت اگر `.env.docker` نباشد آن را از نمونه با رمزهای تصادفی می‌سازد،
تصویر را build می‌کند، سرویس‌ها را بالا می‌آورد و نشانی‌ها را چاپ می‌کند.
سپس: <http://127.0.0.1:8011/>

## اجرای دستی

```powershell
Copy-Item .env.docker.example .env.docker   # فقط بار اول؛ رمزها را عوض کنید
docker compose --env-file .env.docker up -d --build
docker compose --env-file .env.docker ps
docker compose --env-file .env.docker logs -f web
```

توقف: `docker compose --env-file .env.docker down`
(داده‌ها باقی می‌مانند؛ برای پاک کردن کامل: `down -v`)

> گزینهٔ `--env-file .env.docker` لازم است، چون Compose متغیرهای
> `POSTGRES_*` و `WEB_PORT` را از همین فایل می‌خواند. فایل `.env` محلی
> (مخصوص اجرای بدون Docker) دست‌نخورده می‌ماند.

## اجرا روی اوبونتو / لینوکس (Docker)

برای بردن پروژه به اوبونتو همین فایل‌های Docker کافی است؛ فقط باید Docker Engine و
افزونهٔ Compose نصب باشند.

### پیش‌نیاز

```bash
sudo apt update
sudo apt install -y docker.io docker-compose-v2   # یا: docker-compose-plugin
sudo systemctl enable --now docker
sudo usermod -aG docker "$USER"                   # سپس یک‌بار از حساب خارج و وارد شوید
```

بررسی نصب:

```bash
docker version
docker compose version
```

> اگر `docker compose` شناخته نشد، افزونهٔ Compose را از مخزن رسمی Docker
> (`docker-compose-plugin`) نصب کنید.

### اجرا و توقف

`start-server.sh` و `stop-server.sh` معادل‌های لینوکسیِ `start-server.bat` و
`stop-server.bat` هستند و هر دو روی Docker کار می‌کنند:

```bash
chmod +x start-server.sh stop-server.sh docker-up.sh docker-down.sh
bash start-server.sh              # ساخت تصویر و بالا آوردن سرویس‌ها
bash start-server.sh --no-build   # بالاآوردن بدون build مجدد تصویر
bash stop-server.sh               # توقف؛ دادهٔ PostgreSQL باقی می‌ماند
bash stop-server.sh --volumes     # حذف دادهٔ پایگاه‌داده و تصاویر بارگذاری‌شده
```

در اولین اجرا، اسکریپت `.env.docker` را از نمونه با رمزهای تصادفی می‌سازد
(مانند نسخهٔ ویندوز). اگر فایل اجراپذیر است می‌توانید `./start-server.sh` را هم بزنید.

دستورهای معادل دستی:

```bash
docker compose --env-file .env.docker up -d --build
docker compose --env-file .env.docker ps
docker compose --env-file .env.docker logs -f web
docker compose --env-file .env.docker down
```

سپس: <http://127.0.0.1:8011/>

### انتقال پوشه به اوبونتو

پوشهٔ پروژه را با `scp`/`rsync` یا فشرده‌سازی منتقل کنید. نکتهٔ مهم: فایل‌های
`.sh` باید پایان‌خط **LF** داشته باشند؛ فایل `.gitattributes` (خط `*.sh text eol=lf`)
این را برای Git تضمین می‌کند. بعد از انتقال یک‌بار `chmod +x *.sh` بزنید.
برای شروع با دادهٔ خالی، `.env`، `.env.docker`، `.venv`، `.pgdata`،
`.pgdata_test` و `media` را منتقل نکنید. لوگوی شرکت در
`static/behpajooh-logo.png` است و باید همراه فایل‌های برنامه منتقل شود.
فایل `.env.docker` روی سرور با رمزهای جدید ساخته می‌شود؛ آن را محرمانه نگه دارید.

### دسترسی از شبکه و فایروال

```bash
sudo ufw allow 8011/tcp   # اگر ufw فعال است؛ پورت را با مقدار WEB_PORT خودتان عوض کنید
```

آی‌پی دستگاه را به `DJANGO_ALLOWED_HOSTS` در `.env.docker` اضافه کنید و سپس
`bash stop-server.sh && bash start-server.sh` را اجرا کنید.

برای راه‌اندازی اولیه با دادهٔ خالی، پس از ساخت `.env.docker`، مقدار زیر را با
آی‌پی واقعی سرور جایگزین کنید و سپس سرویس‌ها را دوباره بالا بیاورید:

```text
DJANGO_ALLOWED_HOSTS=localhost,127.0.0.1,192.168.1.100
```

بعد از بالا آمدن سرویس‌ها، حساب اولیه و نقش مدیرعامل را ایجاد کنید. نام کاربری
را در هر دو دستور یکسان وارد کنید؛ گذرواژه هنگام ساخت حساب پرسیده می‌شود:

```bash
docker compose --env-file .env.docker exec web python manage.py createsuperuser
docker compose --env-file .env.docker exec web python manage.py warehouse_roles --user admin --role ceo --reason "initial setup"
```

در دستور دوم به جای `admin` نام کاربری ساخته‌شده را بنویسید. برای عملیات انبار،
ابتدا از صفحهٔ `/admin/` یک کاربر جداگانه بسازید و سپس نقش انباردار را به او بدهید:

```bash
docker compose --env-file .env.docker exec web python manage.py warehouse_roles --user storekeeper --role storekeeper --reason "initial setup"
```

در این دستور به جای `storekeeper` نام کاربری واقعی انباردار را بنویسید. شماره
پورت فقط باید در شبکهٔ شرکت قابل دسترسی باشد. دسترسی از اینترنت نیازمند پیکربندی
جداگانهٔ HTTPS است.

### پشتیبان‌گیری روی اوبونتو

```bash
docker compose --env-file .env.docker exec -T db pg_dump -U wms warehouse > backup.sql
docker compose --env-file .env.docker exec -T web tar -C /app/media -czf - . > media-backup.tar.gz
```

هر دو فایل را در جایی خارج از سرور نگه دارید؛ پشتیبان پایگاه‌داده به‌تنهایی شامل
تصاویر کالا نیست. اگر نام کاربر یا پایگاه‌داده را تغییر داده‌اید، مقادیر دستور
`pg_dump` را با تنظیمات خود جایگزین کنید.

## تنظیمات `.env.docker`

| کلید | توضیح |
| --- | --- |
| `DJANGO_SECRET_KEY` | کلید امنیتی؛ مقدار تصادفی بلند |
| `DJANGO_DEBUG` | در Docker پیش‌فرض `0` |
| `DJANGO_ALLOWED_HOSTS` | دامنه/آی‌پی‌های مجاز، جداشده با کاما |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | فقط اگر پشت دامنه/پروکسی HTTPS هستید |
| `POSTGRES_DB` / `POSTGRES_USER` / `POSTGRES_PASSWORD` | اعتبار پایگاه‌داده |
| `WEB_PORT` | پورت وب روی میزبان (پیش‌فرض `8011`) |
| `DJANGO_SEED_DEMO` | `1` = ساخت داده نمایشی در اولین اجرا |
| `DJANGO_SUPERUSER_USERNAME` / `_PASSWORD` / `_EMAIL` | ساخت خودکار سوپریوزر (اختیاری) |

نکته: `DATABASE_URL` به‌صورت خودکار در `docker-compose.yml` از همین مقادیر
ساخته می‌شود و به `db:5432` اشاره می‌کند.

## اولین ورود

یکی از دو راه:

- در `.env.docker` مقادیر `DJANGO_SUPERUSER_*` را بگذارید و `docker-up.bat` را
  دوباره اجرا کنید (entrypoint سوپریوزر را می‌سازد).
- یا داده نمایشی: `DJANGO_SEED_DEMO=1` (کاربران `manager` / `storekeeper` / `viewer`).

## دسترسی از شبکهٔ محلی

۱. آی‌پی دستگاه را به `DJANGO_ALLOWED_HOSTS` اضافه کنید (مثلاً `192.168.1.116`).
۲. در ویندوز یک قاعدهٔ فایروال برای پورت `WEB_PORT` بسازید.
۳. `docker compose --env-file .env.docker up -d` را دوباره اجرا کنید.

## پشتیبان‌گیری

```powershell
docker compose --env-file .env.docker exec -T db pg_dump -U wms warehouse > backup.sql
docker compose --env-file .env.docker exec -T db psql -U wms -d warehouse < backup.sql
```

## تست‌ها در Docker

```powershell
docker compose --env-file .env.docker run --rm web python manage.py test inventory
```

## نکات

- entrypoint در هر بار بالا آمدن، `migrate` را اجرا می‌کند (idempotent است).
- فایل‌های استاتیک در زمان build با `collectstatic` جمع و با whitenoise سرو می‌شوند؛
  `DEBUG=0` مشکلی ایجاد نمی‌کند.
- امضاها در پایگاه‌داده ذخیره می‌شوند (BinaryField)، پس حجم فایل جدا لازم نیست.
- برای اینترنت/HTTPS واقعی، یک reverse proxy (nginx/Caddy) جلوی پورت `8011` بگذارید.
