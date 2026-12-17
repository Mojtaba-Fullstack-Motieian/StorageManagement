# AGENTS.md — قواعد کار در این مخزن

## انکودینگ (مهم)
- همهٔ فایل‌های متنی (`.md`, `.py`, `.html`, `.js`, `.css`) **UTF-8** هستند.
- در PowerShell 5.1 هرگز `Get-Content` را بدون `-Encoding` اجرا نکن. همیشه:
  `Get-Content -LiteralPath <file> -Encoding UTF8`
- فایل‌های `.md` اصلی (`Architecture.md`, `README.md`, `MIGRATION.md`) BOM دارند تا حتی خواندنِ پیش‌فرض هم درست باشد.

## صرفه‌جویی توکن (ترتیب مطالعه)
- نقطهٔ شروع: `Architecture.md` بخش ۳ («وظیفه → فایل‌ها»)؛ فقط همان فایل‌های لازم را باز کن.
- قبل از خواندن فایل بزرگ: `rg -n "def <name>|class <Name>"` برای گرفتن شماره خط، سپس فقط همان بازه را بخوان.
- فایل‌های بزرگ را کامل نخوان اگر فقط بخشی لازم است: `inventory/views.py`, `inventory/request_views.py`, `inventory/services.py`, `inventory/tests/*`.
- خروجی ابزار را کوتاه نگه دار (`max_output_tokens` کم، `-Tail`/`-First`).
- بعد از `apply_patch` فایل را دوباره نخوان؛ خودِ ابزار موفقیت را تأیید می‌کند.

## تست
- ابتدا ماژول متأثر: `.\\.venv\\Scripts\\python.exe scripts\\run_tests.py inventory.tests.test_workflow`
- در پایان کل مجموعه: `.\\.venv\\Scripts\\python.exe scripts\\run_tests.py`

## قواعد دامنه
- موجودی فقط با `services.post_document` تغییر می‌کند.
- گردش درخواست در `inventory/workflow.py`؛ جزئیات در `Architecture.md` بخش ۵.
