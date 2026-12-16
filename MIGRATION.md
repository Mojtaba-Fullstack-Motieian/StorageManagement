# راهنمای انتشار گردش درخواست کالا

## درخواست چندقلمی، امضا و چاپ

پیش از انتشار، پشتیبان PostgreSQL بگیرید و `python manage.py migrate --plan` و سپس `python manage.py migrate` را روی نسخه آزمایشی اجرا کنید. مهاجرت‌های `accounts/0003` و `inventory/0004` و `inventory/0005` تصویر امضا و پرونده را اضافه می‌کنند و شماره، تاریخ، حواله و تاریخچه درخواست‌های قبلی را حفظ می‌کنند. امضا، واحد و تاریخ نیاز قدیمی در صورت نبود داده خالی می‌مانند. نام شرکت در سربرگ از `WAREHOUSE_COMPANY_NAME` خوانده می‌شود.

از منوی حساب، «تصویر امضای ثبت‌شده» را باز کنید و PNG را بارگذاری کنید. در «درخواست کالا» قلم‌ها را اضافه کنید؛ در پرونده روی «چاپ فرم درخواست» و سپس «چاپ / ذخیره به‌صورت PDF» کلیک کنید. دسترسی چاپ هر قلم تابع دسترسی همان قلم است؛ نام کالای مرتبط و سریال قطعات تحویل‌شده برای افراد مجاز به مشاهده آن قلم نمایش داده می‌شود. تصاویر در پایگاه داده نگهداری می‌شوند و نشانی عمومی مجزا ندارند.

فایل‌های این مرحله: `accounts/models.py`، `accounts/signatures.py`، `accounts/urls.py`، `accounts/migrations/0003_user_signature_png.py`، `config/settings.py`، `inventory/models.py`، `inventory/request_views.py`، `inventory/workflow.py`، `inventory/services.py`، `inventory/urls.py`، مهاجرت‌های `inventory/0004` و `inventory/0005`، `inventory/tests/test_workflow.py`، `templates/base.html`، `templates/accounts/signature.html`، قالب‌های `templates/inventory/request_*.html` و قالب‌های جزئیات سند و کارتابل.

ابتدا در محیط آزمایشی از نسخه‌ای از پایگاه داده فعلی استفاده کنید. روی داده اصلی مهاجرت انجام نشده است.

1. پیش از تغییر، نوشتن در سامانه را متوقف کنید؛ با ابزارهای PostgreSQL و اطلاعات اتصال محیط، پشتیبان بگیرید: `pg_dump -Fc -f warehouse-before.dump warehouse`. دسترسی به فایل پشتیبان را محدود کنید. تنظیمات محیط را جداگانه و امن نگه دارید.
2. پایگاه آزمایشی مجزا بسازید: `createdb warehouse_staging` و `pg_restore --exit-on-error --dbname=warehouse_staging warehouse-before.dump`. با تنظیم `DATABASE_URL` به پایگاه آزمایشی و بررسی نام آن، سپس `python manage.py migrate --plan`، `python manage.py migrate` و `python manage.py check` را اجرا کنید. نمونه‌های اسناد قطعی قدیمی، تعداد و شناسه قطعه‌ها و موجودی را قبل و بعد مقایسه کنید.
3. `python manage.py warehouse_roles` حساب‌های دارای نقش قدیمی مدیر یا مشاهده‌گر را فهرست می‌کند. این نقش‌ها خودکار تبدیل نمی‌شوند. نقش قدیمی انباردار همان نقش صریح باقی می‌ماند. از فهرست و اطلاعات مورد تأیید شرکت برای تخصیص حساب‌ها استفاده کنید.
4. مسیر نگهداری فقط برای مسئول دارای دسترسی به میزبان و پایگاه داده است. نمونه تخصیص: `python manage.py warehouse_roles --user approved-ceo --role ceo --reason "تأیید شرکت"`؛ گزینه‌های دیگر: `storekeeper`، `middle` و `employee`. برای کاربر عادی `--supervisor USERNAME` الزامی است. برای حساب اولیه تازه، مسئول می‌تواند ابتدا با `createsuperuser` حساب بسازد و سپس نقش صریح به آن بدهد؛ مسیر مدیریت عمومی جنگو در وب فعال نیست. حساب‌ها را از طریق نقش عملیاتی بررسی کنید، زیرا superuser به‌تنهایی مجوز عملیاتی نمی‌دهد.
5. انباردار از «کالاها» فهرست نیازمند تکمیل را باز کند و مصرفی، پروژه و سیاست خروج را صریح تعیین کند. اسناد خروج قطعی قدیمی حفظ می‌شوند. پیش‌نویس قدیمی خروج فاقد درخواست معتبر قابل قطعی کردن نیست؛ اگر هنوز تحویل لازم است، درخواست جدید بسازید.
6. پس از تأیید تست‌های نقش و نتیجه مهاجرت آزمایشی، با پشتیبان تازه همین مراحل را برای محیط اصلی تکرار کنید. در صورت نیاز به بازگشت، برنامه قبلی و پشتیبان پیش از انتشار را با هم بازیابی کنید. عملیات ثبت‌شده پس از پشتیبان باید قبل از بازگشت بررسی و جداگانه حفظ شوند.

## آزمایش نقش‌ها

| نقش | مسیر آزمایش |
| --- | --- |
| کاربر عادی | درخواست کالا را فقط با انتخاب پروژه و تسک ثبت کند؛ بدون آن‌ها درخواست ذخیره نشود؛ وضعیت را در درخواست‌های من و اعلان‌ها ببیند؛ مسیر مستقیم موجودی و فایل گزارش باید ۴۰۳ باشد. |
| مدیر میانی | کاربر زیرمجموعه بسازد، برای پروژه‌های تعریف‌شده مدیرعامل تسک تعریف کند و درخواست ارجاع‌شده همان کاربر را بررسی کند؛ به کاربر مدیر دیگر، موجودی و خروجی گزارش دسترسی نداشته باشد. |
| مدیرعامل | مدیر میانی و پروژه با کد دلخواه بسازد؛ پس از تأیید مدیر میانی تصمیم بگیرد؛ گزارش را با بازه ساعت بگیرد؛ ثبت خروج و ارجاع مجدد ممنوع باشد. |
| انباردار | برای هر قلم، بازبینی مدیر یا درخواست خرید را انتخاب کند؛ در بازبینی مدیر امضاهای لازم را تعیین کند؛ درخواست خرید همیشه به تأیید مدیر میانی و مدیرعامل نیاز دارد. |

`python scripts/run_tests.py` مجموعه تست را روی PostgreSQL آزمایشی اجرا می‌کند. برای سناریوهای جدید: `python scripts/run_tests.py inventory.tests.test_workflow`.

## تصمیم‌های شرکت

- انباردار برای هر قلم فقط یک گزینهٔ بازبینی مدیر یا خرید انتخاب می‌کند. در بازبینی مدیر مسیر امضاها انتخاب می‌شود و برای خرید هر دو امضا الزامی است. اگر تأییدکننده واجد شرایط وجود نداشته باشد، درخواست در وضعیت «نیازمند تعیین مسیر تأیید» می‌ماند. ممنوعیت خودتأییدی پابرجاست.
- حساب‌های قدیمی و سیاست خروج کالاهای قدیمی نیازمند تصمیم صریح هستند. تأیید خرید تنها مجوز داخلی است و ورود فیزیکی به رسید مستقل نیاز دارد.

## فایل‌های تغییرکرده

- حساب‌ها: `accounts/models.py`، `accounts/forms.py`، `accounts/views.py`، `accounts/urls.py`، `accounts/migrations/0002_user_supervisor_alter_user_role.py` و `accounts/management/commands/warehouse_roles.py`.
- انبار: `inventory/models.py`، `inventory/services.py`، `inventory/workflow.py`، `inventory/request_views.py`، `inventory/forms.py`، `inventory/views.py`، `inventory/urls.py`، `inventory/decorators.py`، `inventory/context_processors.py` و مهاجرت‌های `inventory/migrations/0002_*.py` و `inventory/migrations/0003_notification.py`.
- رابط: `templates/base.html`، `templates/accounts/user_form.html`، `templates/accounts/user_list.html`، `templates/inventory/item_form.html`، `templates/inventory/item_list.html`، `templates/inventory/dashboard.html`، `templates/inventory/document_list.html`، `templates/inventory/document_detail.html`، `templates/inventory/document_confirm.html`، `templates/inventory/workflow_form.html`، `templates/inventory/workflow_list.html`، `templates/inventory/workflow_detail.html`، `templates/inventory/events.html`، `templates/inventory/notifications.html` و `templates/inventory/legacy_role.html`.
- مسیرها، مستندات و تست‌ها: `config/urls.py`، `README.md`، `MIGRATION.md` و `inventory/tests/{factories,test_permissions,test_posting,test_views,test_workflow}.py`.
