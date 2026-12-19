# معماری پروژه — سامانه مدیریت انبار

> این فایل «نقشه» پروژه است، نه مستند کامل. هدفش این است که یک عامل هوش مصنوعی
> **بدون خواندن کل کدبیس** بفهمد هر موضوع کجاست، چه قواعدی شکستنی‌اند و برای هر وظیفه
> دقیقاً کدام چند فایل را باید بخواند. اگر جایی بین این فایل و کد اختلاف بود،
> **کد منبع حقیقت است** و این فایل باید اصلاح شود.

---

## ۱. شناسنامه

| مورد | مقدار |
| --- | --- |
| نوع پروژه | اپلیکیشن وب تک‌انباره (WMS) |
| فناوری | Django 5.2 + PostgreSQL + قالب‌های Django (بدون SPA) |
| زبان رابط | فارسی، RTL (`dir="rtl"`, `LANGUAGE_CODE="fa"`) |
| منطقه زمانی | `Asia/Tehran`، ذخیره با `USE_TZ=True` |
| تاریخ‌ها | ورودی/نمایش شمسی (`YYYY/MM/DD`)، ذخیره میلادی (`DateField`) |
| کاربر سفارشی | `accounts.User` (نقش ثابت روی کاربر) |
| نقطه ورود | `manage.py` → `config.settings` → `config.urls` |
| اجرای محلی | `start-server.bat` یا `scripts/start.ps1` روی پورت `8011` |
| اجرای Docker | `docker-up.bat` یا `docker compose --env-file .env.docker up -d` (راهنما: `DOCKER.md`) |
| تست | ۵۹ تست روی PostgreSQL واقعی با `scripts/run_tests.py` |

وابستگی‌ها: `requirements.txt` (Django, psycopg, jdatetime, tzdata) و
`requirements-dev.txt` (افزودن `pgserver` برای PostgreSQL همراه پروژه).

---

## ۲. نقشهٔ پوشه‌ها (هر فایل یک مسئولیت)

### ریشه

| فایل | مسئولیت |
| --- | --- |
| `manage.py` | ورودی استاندارد Django |
| `.env` / `.env.example` | تنظیمات محیط؛ `.env` هرگز commit نمی‌شود |
| `start-server.bat` / `stop-server.bat` | پوستهٔ ویندوزی برای `scripts/start.ps1` / `stop.ps1` |
| `README.md` | راهنمای کاربری/راه‌اندازی (بخش‌هایی از آن قدیمی است؛ به کد اعتماد کنید) |
| `MIGRATION.md` | راهنمای انتشار و مهاجرت نقش‌ها/داده |
| `Architecture.md` | همین فایل |

### `config/`

| فایل | مسئولیت |
| --- | --- |
| `config/settings.py` | خواندن `.env` بدون کتابخانهٔ خارجی، `DATABASE_URL`، اپ‌ها، قالب‌ها، لاگ، `WAREHOUSE_COMPANY_NAME` |
| `config/urls.py` | فقط دو include: `inventory.urls` و `accounts.urls` (هر دو روی ریشه) |
| `config/wsgi.py` / `asgi.py` | نقاط ورود سرور |

### `accounts/` (کاربر، نقش، امضا، مدیریت کاربران)

| فایل | مسئولیت |
| --- | --- |
| `accounts/models.py` | `User` (AbstractUser + `role`, `phone`, `signature_png`, `supervisor`) و `Role`؛ همهٔ propertyهای مجوز (`can_post_inout`, `can_manage_users`, ...) |
| `accounts/forms.py` | `UserForm` (ساخت/ویرایش کاربر، هش گذرواژه) |
| `accounts/views.py` | `user_list`, `user_create`, `user_edit`, `transfer`؛ دامنهٔ کاربرانِ قابل‌مدیریت |
| `accounts/signatures.py` | آپلود و **اعتبارسنجی سخت‌گیرانهٔ PNG** امضا (CRC، IHDR، اندازه، decompress) |
| `accounts/urls.py` | مسیرهای ورود/خروج/تغییر رمز/کاربران/امضا |
| `accounts/admin.py` | ثبت `User` در ادمین جنگو |
| `accounts/management/commands/warehouse_roles.py` | ابزار CLI تخصیص نقش عملیاتی به حساب‌های قدیمی + ثبت audit |

### `inventory/` (قلب دامنه)

| فایل | مسئولیت |
| --- | --- |
| `inventory/models.py` | تمام مدل‌های دامنه + قیدها + قواعد تغییرناپذیری (جزئیات در بخش ۴) |
| `inventory/services.py` | **منطق ثبت قطعی**: شماره‌گذاری اتمی، اعتبارسنجی، `post_document` تراکنشی، ساخت `ItemUnit`، نوشتن `StockLedgerEntry` |
| `inventory/workflow.py` | **گردش درخواست کالا**: `audit`, `event`, `transition`, `route`, `send_spec`, `process` (match/purchase/send_spec/confirm_spec/reject_spec/send_approvals/approve/reject/refer/deliver/refresh) |
| `inventory/views.py` | ویوهای انبار: داشبورد، کالا، اسناد، گزارش‌ها، API قطعه‌ها |
| `inventory/request_views.py` | ویوهای درخواست/کارتابل/چاپ/اعلان/پروژه/تسک/رویدادها + فرم‌های درون‌فایلی |
| `inventory/forms.py` | `ItemForm`, `DocumentHeaderForm`, `DocumentLineForm`, `DocumentLineFormSet`, فیلد تاریخ شمسی |
| `inventory/jalali.py` | تبدیل/اعتبارسنجی تاریخ شمسی و نرمال‌سازی ارقام فارسی/عربی |
| `inventory/decorators.py` | `roles_required`, `not_viewer`, `stock_required` |
| `inventory/context_processors.py` | ساخت `NAV_LINKS` منو بر اساس نقش |
| `inventory/templatetags/wms_extras.py` | فیلترهای `jalali`, `qty`, `signed`, `status_class` |
| `inventory/admin.py` | ثبت مدل‌ها در ادمین |
| `inventory/urls.py` | تمام مسیرهای `app_name="inventory"` |
| `inventory/management/commands/seed_demo_data.py` | دادهٔ نمایشی (کاربر/کالا/سند) |
| `inventory/tests/*` | تست‌ها (بخش ۱۰) |
| `inventory/migrations/0001..0006` | تاریخچهٔ اسکیما (بخش ۱۱) |

### `templates/` و `static/`

| مسیر | مسئولیت |
| --- | --- |
| `templates/base.html` | چیدمان، منو از `NAV_LINKS`، پیام‌ها، بلوک‌های `content`/`extra_scripts` |
| `templates/partials/_field.html` | رندر یکدست فیلد + خطا |
| `templates/partials/_pagination.html` | صفحه‌بندی |
| `templates/inventory/_line_form.html` | قالب خالی ردیف سند برای کلون‌کردن با JS |
| `templates/inventory/request_line_fields.html` | فیلدهای ردیف درخواست (formset) |
| `static/css/app.css` | تمام استایل (RTL) |
| `static/js/document_form.js` | ردیف‌های پویای سند، جست‌وجوی کالا، انتخاب قطعه، ورود سریال |
| `static/js/request_review.js` | نمایش/مخفی‌کردن بخش‌های فرم بازبینی بر اساس `decision` |

### `scripts/`

| فایل | مسئولیت |
| --- | --- |
| `scripts/pg_local.py` | بالا آوردن PostgreSQL همراه پروژه (`pgserver`) + کپی `tzdata` + ساخت دیتابیس |
| `scripts/dev_postgres.py` | CLI: `start --write-env` / `stop` / `uri` |
| `scripts/run_tests.py` | ساخت PostgreSQL موقت، اجرای `manage.py test`، پاک‌سازی |
| `scripts/start.ps1` | استارت DB → migrate → باز کردن مرورگر → `serve_lan.ps1` |
| `scripts/serve_lan.ps1` | قاعدهٔ فایروال + `runserver 0.0.0.0:8011` |
| `scripts/stop.ps1` | توقف سرور/DB و آزادسازی قفل پوشه |

---

## ۳. «وظیفه → فایل‌ها» (برای نخواندن کل پروژه)

از مهاجرت `0026_warehouse_controls`، قواعد رزرو، تطبیق خرید، پرداخت، تحویل و تسویه در [راهنمای کنترل‌های انبار](WarehouseControls.md) آمده است. برای این مسیرها، قواعد جدید بر شرح قدیمی گردش اولویت دارند.

اول این جدول را ببینید؛ فقط ستون «بخوانید» را باز کنید.

| اگر وظیفه این است... | بخوانید | معمولاً لازم نیست |
| --- | --- | --- |
| تغییر موجودی/ثبت سند/قواعد انبار | `inventory/services.py`, `inventory/models.py` (بخش `Document*`, `ItemBalance`, `StockLedgerEntry`) | کل `views.py` |
| افزودن/تغییر فیلد کالا | `inventory/models.py` (`Item`), `inventory/forms.py` (`ItemForm`), `templates/inventory/item_form.html`, `inventory/migrations/` | `workflow.py` |
| تغییر واحدهای شمارش | `inventory/models.py` (`Unit`), `inventory/forms.py` (`UnitForm`, `ItemForm`), `inventory/views.py` (`units`), `templates/inventory/unit_form.html` | `workflow.py` |
| تغییر فرم سند یا ردیف‌ها | `inventory/forms.py` (`Document*`), `inventory/views.py` (`document_create/edit/confirm`), `static/js/document_form.js`, `templates/inventory/document_form.html` | `request_views.py` |
| تغییر گردش تأیید درخواست | `inventory/workflow.py`, `inventory/request_views.py` (`fields_for`, `detail`, `queue`), `inventory/models.py` (`GoodsRequest`, `RequestStatus`) | `services.py` (مگر ثبت خروج) |
| تغییر کارتابل/فهرست‌ها | `inventory/request_views.py` (`queue`, `line_scope`, `approvals`) + قالب `workflow_list.html` | مدل‌ها |
| جست‌وجوی پیشرفته کالا | `inventory/search.py`, `templates/inventory/item_search.html`, `inventory/tests/test_item_search.py` | گردش درخواست |
| تغییر نقش‌ها/دسترسی | `accounts/models.py`, `inventory/decorators.py`, `inventory/context_processors.py`, تست `test_permissions.py` | قالب‌ها |
| تغییر امضا/چاپ فرم | `accounts/signatures.py`, `inventory/request_views.py` (`signature_slots`, `print_case`), `templates/inventory/request_print.html` | `services.py` |
| تغییر تاریخ شمسی | `inventory/jalali.py`, `inventory/forms.py` (`JalaliDateField`), فیلتر `wms_extras.jalali` | — |
| تغییر گزارش‌ها | `inventory/views.py` (`report_stock`, `report_movements`), `inventory/request_views.py` (`events`) | `workflow.py` |
| امانت، نصب پروژه و مرجوعی | `inventory/return_views.py`, `inventory/models.py` (`GoodsReturn`, `RequestPurpose`), `inventory/services.py` (`post_document`) | فرم سند عمومی |
| تأیید مصرف، انتقال و تسویه پرسنل | `inventory/custody.py`، `inventory/clearance.py`، `accounts/models.py` | کارکرد |
| پرداخت و تطبیق خرید | `inventory/purchasing.py`، `inventory/workflow.py`، `inventory/request_views.py` | فرم عمومی سند |
| تغییر منو/چیدمان | `inventory/context_processors.py`, `templates/base.html`, `static/css/app.css` | — |
| تغییر راه‌اندازی/تست/DB | `scripts/*`, `config/settings.py`, `requirements*.txt` | کد دامنه |
| افزودن مسیر جدید | `inventory/urls.py` یا `accounts/urls.py` + ویو + قالب | — |

**ترتیب مطالعهٔ پیشنهادی برای هر وظیفهٔ دامنه‌ای:** `models.py` → `services.py`/`workflow.py` → ویو مربوطه → قالب → تست مربوطه.

نوع استفاده برای هر قلم درخواست جدید الزامی است؛ درخواست‌های قدیمی با نوع استفاده نامشخص باقی می‌مانند. مرجوعی ابتدا در انتظار دریافت انبار است و مقدار آن از سهم قابل مرجوعی همان تحویل کسر می‌شود. تأیید انباردار در یک تراکنش سند ورود مرتبط با سند خروج را با `post_document` قطعی می‌کند؛ برای کالای سریال‌دار همان قطعه‌های تحویل‌شده به انبار بازمی‌گردند.

فیلد قدیمی `Item.min_stock` فقط برای حفظ داده‌های قبلی در پایگاه داده نگهداری می‌شود و در فرم‌ها، گزارش‌ها یا منطق موجودی کاربردی ندارد.

---

## ۴. مدل داده (خلاصهٔ عملی)

### موجودیت‌ها

| مدل | نکتهٔ کلیدی |
| --- | --- |
| `Category` | دسته‌بندی درختی با `parent` اختیاری و نام یکتا؛ فیلتر شاخه فقط در فرم بررسی انباردار است و در درخواست ذخیره نمی‌شود. |
| `Unit` | واحد شمارش که انباردار تعریف می‌کند؛ `name` یکتا؛ `code` خودکار؛ `allow_decimal` (اجازهٔ مقدار اعشاری یا فقط صحیح)؛ «عدد» و «متر» از پیش تعریف شده‌اند؛ همه‌جا فقط از این فهرست انتخاب می‌شود |
| `Item` | کالا؛ `internal_code` = **کد فنی** یکتا (ورود انباردار)؛ `serial_number` یکتا و **خودکار** (`ITM-{pk:06d}`)؛ `category`؛ `unit` = کدِ `Unit`؛ `location` = مکان کالا (متن آزاد فارسی/انگلیسی، فقط انباردار می‌بیند)؛ `condition` = `new`/`used` (نو/دست دوم، انتخاب انباردار، پیش‌فرض `new`)؛ `is_loan` (امانت است؟) و `loan_source` (امانت از کجا؛ با `is_loan` الزامی)؛ `item_class` = `specialized`/`general`؛ `specifications` (متن بدون محدودیت)؛ `tracking_mode` = `bulk`/`serial`؛ `approval_policy` = `none`/`middle`/`both`؛ `policy_version` |
| `ItemBalance` | یک‌به‌یک با `Item`؛ **تنها منبع موجودی**؛ قید DB `quantity >= 0` |
| `ItemUnit` | قطعهٔ فیزیکی کالای سریال‌دار؛ `internal_id` یکتا؛ `status` = `in_stock`/`issued` |
| `Document` | سرصفحهٔ سند؛ `doc_type` = `opening`/`receipt`/`issue`/`adjustment`؛ `status` = `draft`/`posted`؛ `submission_token` یکتا |
| `DocumentLine` | قلم سند؛ `effective_quantity()` و `signed_quantity()` منطق مقدار/جهت را دارند |
| `DocumentLineUnit` | اتصال قلم به قطعه‌ها (ورود: `serial_number`؛ خروج: `unit`) |
| `StockLedgerEntry` | دفتر گردش تغییرناپذیر؛ `quantity_delta` + `balance_after` |
| `DocumentSequence` | شمارندهٔ شمارهٔ سند به تفکیک نوع (قفل ردیف) |
| `GoodsRequest` | یک قلم درخواست؛ `status` (`RequestStatus`)؛ `revision`؛ `policy`/`policy_version`؛ `spec_text`/`requester_note`/`spec_round` (تبادل مشخصات با متقاضی)؛ `needed_to` (تاریخ نیاز، شمسی در ورودی/نمایش) و `needed_from` برای حفظ داده‌های قدیمی؛ `available_quantity`/`shortfall_quantity` (تفکیک تأمین از موجودی و خرید مابقی) |
| `ItemImage` | تصویر کالا؛ `item` (چند تصویر برای هر کالا)؛ `image` (فایل در `MEDIA_ROOT`)؛ `uploaded_by`؛ `created_at`؛ فقط انباردار ثبت/حذف می‌کند و فقط انباردار و مدیرعامل می‌بینند |
| `RequestCase` | پروندهٔ درخواست چندقلمی؛ `project`/`task`/`explanation` |
| `Project` / `Task` | پروژهٔ CEO و تسکِ مدیر میانی؛ `Task` یکتا در هر پروژه |
| `AuditEvent` | رویداد تغییرناپذیر؛ `kind`, `record`, `details(JSON)`, `signature_png`, `signed_name`, `visible` |
| `Notification` | صف اعلان برای `recipient` روی یک `AuditEvent` |

### قواعد شکستنی (اگر تغییرشان می‌دهید، تست‌ها را هم به‌روز کنید)

1. **موجودی فقط با `post_document` تغییر می‌کند.** هیچ ویو/فرمی مستقیماً `ItemBalance` را نمی‌نویسد.
2. **پیش‌نویس بی‌اثر است.** `Document.status=draft` هیچ ردیفی در ledger/موجودی نمی‌سازد.
3. **سند قطعی تغییرناپذیر است.** `Document.save/delete` روی `posted` خطا می‌دهد؛ اصلاح فقط با سند `adjustment` + علت.
4. **`StockLedgerEntry` و `AuditEvent` قابل حذف/ویرایش نیستند.**
5. **شمارهٔ سند اتمی است:** `next_document_number` با `select_for_update` روی `DocumentSequence`؛ قالب `PREFIX-{سال شمسی}-{0000}`.
6. **شناسهٔ قطعه:** `f"{item.internal_code}-{n:05d}"` از `next_unit_internal_id`.
7. **تغییر `tracking_mode` پس از اولین گردش قطعی ممنوع است** (`Item.save` + `ItemForm`).
8. **کالای سریال‌دار باید واحد «عدد» باشد** و مقدارش از تعداد قطعه‌ها مشتق می‌شود، نه ورودی دستی.
9. **شماره سریال در سطح هر کالا یکتاست** (قید شرطی DB + اعتبارسنجی فرم/سرویس).
10. **خروج (`issue`) فقط با درخواست آمادهٔ متناظر** قابل ثبت است (`post_document` تطابق item/quantity/status/policy_version را چک می‌کند).
11. **`policy_version` کالا** با تغییر `approval_policy` یا `is_active` در `item_edit` یک واحد بالا می‌رود؛ درخواستِ با نسخهٔ قدیمی باید دوباره مسیریابی شود.
12. **`submission_token`** از ارسال دوبارهٔ فرم سند جلوگیری می‌کند (idempotency).
13. **`post_document` دوباره‌فراخوانی روی سند posted بی‌اثر است.**
14. **هر کالا کد فنی یکتا دارد** (`Item.internal_code`؛ ورودی انباردار) **و سریال خودکار سامانه** (`Item.serial_number`؛ در `Item.save` بعد از اولین ذخیره ست می‌شود، `ITM-{pk:06d}`).
15. **هر کالا در یک `Category` قرار می‌گیرد** و `item_class` آن `specialized` یا `general` است؛ برای کالای تخصصی مشخصات کامل در فرم و کد مدل سازنده در اعتبارسنجی مدل الزامی است.
16. **پیشنهاد کالای عمومی یا تخصصی پیش از ارسال برای مجوز، باید تأیید متقاضی را بگیرد** (وضعیت `spec_review` → `spec_confirmed` یا مسیر جداگانهٔ تأمین جزئی)، وگرنه `send_approvals` خطا می‌دهد.
17. **تفکیک تأمین جزئی:** اگر انباردار کالایی را با موجودیِ مثبت ولی کمتر از مقدار درخواستی وصل کند، وضعیت `split_review` می‌شود و پیشنهاد «تأمین `available_quantity` از موجودی + خرید `shortfall_quantity`» برای تأیید متقاضی ارسال می‌شود؛ با تأیید متقاضی (`split_confirmed`) و سپس `send_approvals`، قلم موجودی مسیریابی و یک قلم خرید جداگانه (`purchase=True`) در همان پرونده ساخته می‌شود تا مدیر هر دو را جداگانه تأیید کند. اگر موجودی صفر باشد این تفکیک انجام نمی‌شود و مسیر عادی/خرید طی می‌شود.
18. **واحد شمارش آزاد نیست:** `GoodsRequest.requested_unit` و `Item.unit` فقط از فهرست `Unit` انتخاب می‌شوند (فرم‌های `RequestForm`/`ItemForm` به‌صورت انتخابگر)؛ متن دلخواه پذیرفته نمی‌شود.
19. **مکان کالا فقط برای انباردار:** `Item.location` متن آزاد (فارسی/انگلیسی با یا بدون عدد) است؛ در فرم کالا فقط انباردار آن را ویرایش می‌کند و در `item_detail`/`item_list` فقط برای `user.can_post_inout` (انباردار) نمایش داده می‌شود و برای مدیرعامل/سایر نقش‌ها پنهان است.
20. **بازه نیاز و تاریخ شمسی:** هر قلم دو تاریخ `needed_from`/`needed_to` دارد و `needed_to` باید اکیداً بعد از `needed_from` باشد (اعتبارسنجی `RequestForm.clean`). ورودی این تاریخ‌ها و نمایش تاریخ‌های درخواست (ثبت/تاریخچه/اعلان/چاپ) شمسی است؛ ذخیره در DB میلادی (`DateField`) و تبدیل با `inventory/jalali.py` و فیلتر قالب `jalali`.
21. **اعشاری/صحیح بودن واحد:** هر `Unit` فیلد `allow_decimal` دارد؛ اگر خاموش باشد مقدار باید عدد صحیح باشد. این قاعده در `RequestForm.clean`، `DocumentLineForm.clean`، `workflow.process` (match/purchase) و `services.collect_draft_errors` اعمال می‌شود (کمکی: `unit_allows_decimal`).
22. **وضعیت نو/دست دوم کالا:** هر `Item` فیلد دوتایی `condition` (`ItemCondition`: `new`=نو، `used`=دست دوم) دارد که فقط انباردار در فرم کالا تعیین می‌کند (پیش‌فرض `new`). هنگام تطبیق کالا با درخواست، وضعیت کالای تأمینی برای درخواست‌کننده نمایش داده می‌شود: صفحهٔ قلم (`workflow_detail`)، فهرست پرونده (`request_case`) و فرم چاپ (`request_print`).
23. **کالای امانی:** هر `Item` فیلد `is_loan` (امانت است؟) و متن `loan_source` (امانت از کجا) دارد؛ فقط انباردار در فرم کالا تعیین می‌کند و اگر `is_loan` روشن باشد `loan_source` الزامی است (`ItemForm.clean`؛ در غیر این صورت پاک می‌شود). وضعیت امانت و منبع آن برای درخواست‌کننده و تأییدکنندگان در `workflow_detail`، `request_case` و `request_print` نمایش داده می‌شود.
24. **تصاویر کالا (محرمانه):** `ItemImage` (چند تصویر برای هر کالا)؛ فقط انباردار بارگذاری و حذف می‌کند (`/items/<pk>/images/`، `item_image_upload`/`item_image_delete`) و دیدن آن‌ها فقط برای انباردار و مدیرعامل مجاز است (`item_images` و `item_image_file` با `stock_required`). فایل‌ها در `MEDIA_ROOT` ذخیره می‌شوند ولی هرگز از مسیر استاتیک سرو نمی‌شوند؛ دانلود از ویو کنترل‌شدهٔ `item_image_file` با `FileResponse` انجام می‌شود. فرمت‌های مجاز jpg/jpeg/png/webp/gif و سقف هر فایل ۱۰ مگابایت است.

---

## ۵. گردش درخواست کالا (ماشین وضعیت)

وضعیت‌ها (`RequestStatus`): `new`، `route`، `spec_draft`، `spec_review`، `spec_rejected`،
`spec_confirmed`، `split_review`، `split_rejected`، `split_confirmed`،
`purchase_middle`، `middle`، `ceo`، `ready`، `delivered`؛
پایان‌ها: `rejected`، `purchased`.

```
employee: ثبت درخواست (RequestCase + GoodsRequest[])   (امضا اجباری؛ پروژه و تسک اجباری)
        ▼
      new
        ├─(storekeeper: match، کالای عمومی یا تخصصی)──► spec_review ──(requester confirm)──► spec_confirmed
        │                                          │                                    │
        │                                          └─(requester reject)──► spec_rejected │
        │                     (storekeeper: match دوباره یا purchase) ◄───────────────┘
        │   spec_confirmed ──(keeper: send_approvals؛ موجودی کافی)──► middle → ceo → ready
        ├─(storekeeper: match، عمومی یا تخصصی با موجودی آزاد ناکافی و مثبت)──► split_review
        │        split_review ──(requester confirm_split)──► split_confirmed ──(keeper: send_approvals)──►
        │              قلم موجودی → middle/ceo/ready  +  قلم خرید جداگانه → purchase_middle → ceo → purchased (بدون رفت‌وبرگشت مشخصات)
        │        split_review ──(requester reject_split)──► split_rejected ──(keeper: match دوباره)──► split_review
        ├─(storekeeper: purchase)──► purchase_middle ──(middle approve)──► spec_draft
        │                    spec_draft ──(keeper: send_spec)──► spec_review ◄─► spec_rejected (رفت‌وبرگشت با متقاضی)
        │                    spec_confirmed ──(keeper: send_approvals)──► middle → ceo → purchased
        └─(بدون مسیر کامل)──► route  (نیازمند تعیین مسیر / جایگزینی تأییدکننده)
```

قواعد کلیدی جریان جدید:

- **پیشنهاد کالا**: `match` کالای انتخاب‌شده و مقدار آن را در وضعیت `spec_review` برای متقاضی نمایش می‌دهد، مگر اینکه پیشنهاد تأمین جزئی از ابتدا ثبت شود. برای کالای عمومی بدون مشخصات هم نام و مقدار پیشنهادی نمایش داده می‌شود.
- **رد مشخصات** (`reject_spec` + `requester_note`): وضعیت `spec_rejected` می‌شود و به انبار برمی‌گردد؛ انباردار می‌تواند کالای دیگری `match` کند، مشخصات جدید بفرستد، یا `purchase` کند.
- **خرید کالای تعریف‌نشده**: مشخصات کالا و تعداد خرید روی خود درخواست معلق می‌مانند. پس از تأیید متقاضی، مجوز خرید و مراحل مالی طبق گردش عادی طی می‌شوند. ثبت قطعی رسید، کالا و موجودی را در یک تراکنش ایجاد می‌کند. سند خروج فقط مقدار تأییدشده برای تحویل را از موجودی کم می‌کند.
- **درخواست خرید**: سهم انبار از موجودی آزاد در لحظهٔ ارسال محاسبه می‌شود. موجودی صفر یعنی پیشنهاد خرید کامل به متقاضی. در تأمین ترکیبی فقط سهم انبار رزرو می‌شود. پس از تأیید متقاضی و ارسال برای مجوز، ثبت خروج این سهم مستقل از نتیجهٔ خرید است.
- **مسیر تأیید از خود کالا**: برای درخواست غیرخرید، `policy` از `Item.approval_policy` خوانده می‌شود و انباردار گزینهٔ انتخاب مجوز را نمی‌بیند. اگر `approval_policy` کالا تعیین نشده باشد، `match`/`send_approvals` خطا می‌دهد و باید ابتدا در صفحهٔ ویرایش کالا تنظیم شود.
- **ثبت رفت‌وبرگشت**: هر مرحله به‌صورت `AuditEvent` (`matched`, `spec_sent`, `spec_confirmed`, `spec_rejected`) ثبت و در فرم چاپی (`spec_history`) نمایش داده می‌شود.
- **تفکیک تأمین جزئی**: اگر موجودی کالای انتخابی مثبت ولی کمتر از مقدار درخواستی باشد، `split_review` ساخته می‌شود (`available_quantity` + `shortfall_quantity`) و برای تأیید متقاضی می‌رود. با `confirm_split` و سپس `send_approvals`، قلم موجودی مسیریابی می‌شود و قلم خرید مابقی به‌صورت یک `GoodsRequest` جداگانه (`purchase=True`) در همان پرونده ساخته می‌شود؛ بنابراین مدیر قلم موجودی و قلم خرید را **جداگانه** تأیید/رد می‌کند. `reject_split` + `requester_note` وضعیت را `split_rejected` می‌کند تا انباردار کالای دیگری را وصل کند.
- **دسترسی انباردار در مراحل تأیید**: انباردار فقط در `new`/`route`/`spec_rejected`/`split_rejected` می‌تواند `match`/`purchase` کند. در `middle`/`ceo`/`ready` دیگر اکشن «بررسی و ارسال/خرید» ندارد؛ تنها اگر تأییدکنندهٔ مرحله غایب یا غیرفعال باشد، اکشن «ارجاع مجدد» (`refer`) نمایش داده می‌شود تا درخواست معلق نماند.

### اقدام‌ها در `workflow.process(pk, actor, action, data)`

| action | چه کسی | اثر |
| --- | --- | --- |
| `match` | انباردار | پیشنهاد کالا به متقاضی → `spec_review` یا `split_review`؛ `policy` از `Item.approval_policy` برای مرحلهٔ بعد خوانده می‌شود |
| `purchase` | انباردار | نام قدیمی اقدام پیشنهاد کالا؛ همان قواعد `match` و الزام انتخاب کالا |
| `send_spec` | انباردار | ارسال/بازفرست مشخصات پیشنهادی خرید به متقاضی (`spec_draft`/`spec_rejected` → `spec_review`) |
| `confirm_spec` | متقاضی | تأیید مشخصات ارسالی انبار → `spec_confirmed` |
| `reject_spec` | متقاضی | رد مشخصات + `requester_note` → `spec_rejected` |
| `confirm_split` | متقاضی | تأیید پیشنهاد تأمین جزئی → `split_confirmed` |
| `reject_split` | متقاضی | رد پیشنهاد + `requester_note` → `split_rejected` (انباردار کالای دیگری وصل می‌کند) |
| `send_approvals` | انباردار | از `spec_confirmed`: اگر موجودی ناکافی باشد `split_review` می‌سازد، وگرنه مسیریابی؛ از `split_confirmed`: قلم موجودی را مسیریابی و قلم خرید مابقی را جداگانه می‌سازد. `policy` از `Item.approval_policy` (خرید همیشه `both`) |
| `approve` | مدیر میانی/مدیرعاملِ همان مرحله | `purchase_middle` با کالای مشخص (قلم خرید تفکیک‌شده) → `ceo` یا مستقیم `purchased`؛ `purchase_middle` عمومی (بدون کالا) → `spec_draft`؛ `middle` → `ceo` یا `ready`؛ `ceo` → `ready`/`purchased` |
| `reject` | همان تأییدکننده | `rejected` + دلیل اجباری |
| `refer` | انباردار | ارجاع مجدد (فقط از `route`/`middle`/`ceo` و در رابط فقط وقتی تأییدکنندهٔ مرحله غایب/غیرفعال است) |
| `deliver` | انباردار | ساخت سند `issue` + `post_document` اتمی → `delivered` |
| `refresh` | انباردار | بازبینی نسخهٔ سیاست کالا بدون تحویل |

نکات:

- `route()` مقدار `revision` را +۱ می‌کند و `middle`/`ceo` را از کاربران فعال انتخاب می‌کند؛ اگر تأییدکنندهٔ واجد شرایط نباشد وضعیت `route` می‌ماند.
- `process` همیشه `GoodsRequest` و `User` را با `select_for_update` قفل می‌کند و `action` را با وضعیت فعلی تطبیق می‌دهد.
- `event()` یک `AuditEvent` می‌سازد و در صورت `visible` اعلان‌ها را برای ذی‌نفعان (`requester`, `middle`, `ceo`, انبارداران) می‌سازد.
- امضای هر اقدام از `actor.signature_png` snapshot می‌شود؛ بدون امضا `ValidationError`.
- `signature_slots()` در `request_views.py` امضاها را به چهار جای فرم چاپی (متقاضی/سرپرست اجرایی/مدیرعامل/انباردار) نگاشت می‌کند.
- متن تبادل مشخصات در `GoodsRequest.spec_text`/`requester_note`/`spec_round` و رویدادهای `spec_sent`/`spec_confirmed`/`spec_rejected` در `AuditEvent` نگه داشته می‌شود و در قالب چاپی `spec_history` نمایش داده می‌شود.

---

## ۶. نقش‌ها و دسترسی (ماتریس واقعی کد)

نقش‌ها: `manager` و `viewer` **قدیمی/حل‌نشده** هستند (نیازمند `warehouse_roles`)؛
نقش‌های عملیاتی: `storekeeper`, `middle`, `ceo`, `employee`.

| قابلیت | storekeeper | middle | ceo | employee | viewer |
| --- | --- | --- | --- | --- | --- |
| ساخت/ویرایش کالا و سند | ✅ | ❌ | ❌ | ❌ | ❌ |
| ثبت قطعی `receipt`/`issue` | ✅ | ❌ | ❌ | ❌ | ❌ |
| ثبت قطعی `opening`/`adjustment` | ✅ | ❌ | ❌ | ❌ | ❌ |
| مشاهدهٔ موجودی/گزارش/اسناد | ✅ | ❌ | ✅ | ❌ | ❌ |
| ساخت درخواست کالا | ✅ | ✅ | ✅ | ✅ | ❌ |
| تأیید/رد مرحلهٔ میانی | ❌ | ✅ | ❌ | ❌ | ❌ |
| تأیید/رد مرحلهٔ مدیرعامل | ❌ | ❌ | ✅ | ❌ | ❌ |
| مدیریت کاربران | ❌ | ✅ (کارمندان زیرمجموعه) | ✅ (مدیران میانی) | ❌ | ❌ |
| پروژه‌ها | ❌ | ❌ | ✅ | ❌ | ❌ |
| تسک‌ها | ❌ | ✅ | ❌ | ❌ | ❌ |
| گزارش رویدادها/CSV | ❌ | ❌ | ✅ | ❌ | ❌ |

پیاده‌سازی مجوزها:

- `accounts/models.py`: `can_post_inout` = فقط `storekeeper`؛ `can_post_admin_documents` = همان؛ `can_manage_users` = `ceo|middle`؛ `is_manager_role` = `ceo`؛ `is_viewer_only` = `not can_post_inout`.
- `inventory/decorators.py`: `stock_required` = `storekeeper|ceo`؛ `not_viewer` = هر کسی که `can_post_inout` ندارد را رد می‌کند.
- کنترل نهایی سمت سرور در `services.assert_can_post` / `user_can_post`.

> ⚠️ ناسازگاری شناخته‌شده: `README.md` می‌گوید «موجودی افتتاحیه/اصلاح فقط مدیر»، اما کد فعلی فقط `storekeeper` را مجاز می‌داند (تست `test_ceo_cannot_post_opening` هم همین را تأیید می‌کند). به کد اعتماد کنید.

---

## ۷. خط لولهٔ ثبت قطعی سند (`services.post_document`)

1. `transaction.atomic` + قفل `Document` با `select_for_update`.
2. اگر قبلاً `posted` است → بازگشت بی‌اثر.
3. `assert_can_post` (نقش + الزام درخواست برای `issue`).
4. `collect_draft_errors`: وجود قلم، کالای فعال، الزام قطعه/سریال برای سریال‌دار، تکرار سریال، مقدار > 0، الزام تحویل‌گیرنده/علت.
5. برای `issue`: قفل `GoodsRequest` و تطبیق دقیق با `ready`/item/quantity/policy_version/یک قلم.
6. مرتب‌سازی اقلام: افزایش‌ها قبل از کاهش‌ها (تا موجودی میانی منفی نشود).
7. ساخت `ItemBalance` غایب و قفل همهٔ ردیف‌های موجودی.
8. قفل و اعتبارسنجی قطعه‌های خروجی (تکرار در سند، وضعیت `in_stock`، تعلق به کالا).
9. بررسی کفایت موجودی روی `net_delta` هر کالا.
10. پیمایش اقلام: ساخت `ItemUnit` برای ورود سریال‌دار؛ `issued` کردن قطعه‌های خروج؛ نوشتن `StockLedgerEntry` با `balance_after`.
11. به‌روزرسانی `ItemBalance`، سپس `Document.status=posted` + `posted_by/posted_at`.
12. `audit(...)` و در صورت وجود درخواست، `transition(..., delivered)`.

خطاها: `PostingError` (پیام فارسی + دیکشنری خطا) و `PermissionDenied`؛ ویو `document_post` آن‌ها را به `messages` تبدیل می‌کند.

---

## ۸. نقشهٔ URL

### `inventory` (prefix ندارد)

| URL | name | ویو |
| --- | --- | --- |
| `/` | `dashboard` | `views.dashboard` (مسیریابی بر اساس نقش) |
| `/items/` | `item_list` | `views.item_list` |
| `/items/new/` | `item_create` | `views.item_create` |
| `/items/<pk>/` | `item_detail` | `views.item_detail` |
| `/items/<pk>/edit/` | `item_edit` | `views.item_edit` |
| `/items/<pk>/units.json` | `item_units_api` | `views.item_units_api` |
| `/categories/` | `categories` | `views.categories` (فهرست + ساخت دسته) |
| `/categories/<pk>/` | `category_edit` | `views.categories` (ویرایش دسته) |
| `/units/` | `units` | `views.units` (فهرست + ساخت واحد شمارش) |
| `/units/<pk>/` | `unit_edit` | `views.units` (ویرایش واحد) |
| `/documents/` | `document_list` | `views.document_list` |
| `/documents/new/<slug>/` | `document_create` | `views.document_create` (`issue` → redirect) |
| `/documents/<pk>/` | `document_detail` | `views.document_detail` |
| `/documents/<pk>/edit/` | `document_edit` | `views.document_edit` |
| `/documents/<pk>/confirm/` | `document_confirm` | `views.document_confirm` |
| `/documents/<pk>/post/` | `document_post` | `views.document_post` (POST) |
| `/documents/<pk>/delete/` | `document_delete` | `views.document_delete` (POST) |
| `/reports/stock/` | `report_stock` | `views.report_stock` |
| `/reports/movements/` | `report_movements` | `views.report_movements` |
| `/requests/new/` | `request_create` | `request_views.create` |
| `/requests/mine/` | `requests_mine` | `request_views.queue(mode=mine)` |
| `/requests/inbox/` | `requests_new` | `queue(mode=new)` |
| `/requests/ready/` | `requests_ready` | `queue(mode=ready)` |
| `/requests/approvals/` | `requests_approvals` | `queue(mode=approvals)` |
| `/requests/notifications/` | `notifications` | `request_views.notifications` |
| `/requests/<pk>/` | `request_detail` | `request_views.case_detail` |
| `/requests/<pk>/print/` | `request_print` | `request_views.print_case` |
| `/request-lines/<pk>/` | `request_line` | `request_views.detail` |
| `/projects/`, `/projects/<pk>/` | `projects`, `project_edit` | `request_views.projects` |
| `/tasks/`, `/tasks/<pk>/` | `tasks`, `task_edit` | `request_views.tasks` |
| `/reports/events/` | `events` | `request_views.events` |

### `accounts`

| URL | name | ویو |
| --- | --- | --- |
| `/login/`, `/logout/` | `login`, `logout` | ویوهای آمادهٔ Django |
| `/password/change/` | `password_change` | `PasswordChangeView` |
| `/profile/signature/` | `signature` | `signatures.profile` |
| `/users/`, `/users/new/`, `/users/<pk>/edit/` | `user_list`, `user_create`, `user_edit` | `accounts.views` |
| `/users/transfer/` | `transfer` | `accounts.views.transfer` (POST) |

---

## ۹. نگاشت ویو → قالب

| ویو | قالب |
| --- | --- |
| `dashboard` / `stock_dashboard` | `inventory/dashboard.html` |
| `legacy_role` (نقش حل‌نشده) | `inventory/legacy_role.html` |
| `item_list` / `item_detail` / `item_create|edit` | `inventory/item_list.html` / `item_detail.html` / `item_form.html` |
| `categories` | `inventory/category_form.html` |
| `units` | `inventory/unit_form.html` |
| `document_list` | `inventory/document_list.html` |
| `document_create|edit` | `inventory/document_form.html` (+ `_line_form.html`) |
| `document_detail` / `document_confirm` | `inventory/document_detail.html` / `document_confirm.html` |
| `report_stock` / `report_movements` | `inventory/report_stock.html` / `report_movements.html` |
| `request_create` | `inventory/request_create.html` (+ `request_line_fields.html`) |
| `queue` | `inventory/workflow_list.html` |
| `detail` | `inventory/workflow_detail.html` |
| `case_detail` | `inventory/request_case.html` |
| `print_case` | `inventory/request_print.html` |
| `notifications` | `inventory/notifications.html` |
| `projects` / `tasks` | `inventory/workflow_form.html` |
| `events` | `inventory/events.html` |
| `accounts.*` | `accounts/login.html`, `user_list.html`, `user_form.html`, `signature.html`, `password_change.html` |
| خطا | `403.html`, `404.html` |

---

## ۱۰. تست‌ها

اجرا (PostgreSQL واقعی، بدون نیاز به نصب سرور):

```powershell
.\.venv\Scripts\python.exe scripts\run_tests.py
.\.venv\Scripts\python.exe scripts\run_tests.py inventory.tests.test_workflow
```

| فایل | پوشش |
| --- | --- |
| `test_posting.py` | پیش‌نویس بی‌اثر، ورود/خروج، شناسهٔ قطعه، سریال تکراری، موجودی ناکافی، الزامات `issue`، idempotency، تغییرناپذیری، `adjustment`، تغییر حالت رهگیری |
| `test_permissions.py` | ماتریس نقش‌ها، ۴۰۳ برای viewer، مدیریت کاربران، ریدایرکت ناشناس |
| `test_views.py` | داشبورد، جست‌وجو/فیلتر، چرخهٔ سند از HTTP، API قطعه‌ها، گزارش‌ها |
| `test_concurrency.py` | `TransactionTestCase`: دو/چند حوالهٔ هم‌زمان، خروج هم‌زمان یک قطعه، رسیدهای هم‌زمان |
| `test_workflow.py` | ثبت درخواست، مسیرهای تأیید، خرید، ارجاع، تحویل اتمی، چاپ/امضا، پروژه/تسک، رویدادها/CSV، تحویل موازی |
| `factories.py` | سازندهٔ کاربر/کالا/سند و `stock_up`/`link_approved_request` |

هنگام تغییر دامنه، حداقل تست متناظر همان فایل را اجرا کنید؛ برای تغییر مدل/مهاجرت، کل مجموعه را.

---

## ۱۱. مهاجرت‌ها و داده

| مهاجرت | محتوا |
| --- | --- |
| `inventory/0001_initial` | اسکیمای اولیهٔ انبار |
| `inventory/0002_*` | `Project`, `Item.approval_policy`, `consumable`, `project_related`, ... |
| `inventory/0003_notification` | `Notification` |
| `inventory/0004_*` | `AuditEvent.signature_png`, `signed_name`, ... |
| `inventory/0005_backfill_request_cases` | پرکردن `RequestCase` برای دادهٔ قدیمی |
| `inventory/0006_*` | `Project.code`, `Task`, `RequestCase.project/task` |
| `inventory/0007_*` | `Category`، فیلدهای کالا (`category`, `item_class`, `specifications`, `serial_number`) + پرکردن سریال کالاهای موجود، فیلدهای تبادل مشخصات در `GoodsRequest`، گسترش `RequestStatus` |
| `accounts/0001..0003` | کاربر سفارشی، `supervisor`/نقش‌ها، `signature_png` |

قواعد:

- مدل را تغییر دادید → `makemigrations` + بازبینی فایل + `migrate`؛ مهاجرت دادهٔ موجود را نشکنید.
- `.env` / `.pgdata` / `staticfiles` / `*.log` در `.gitignore` هستند؛ دادهٔ واقعی commit نمی‌شود.
- `seed_demo_data` کاربران `manager`/`storekeeper`/`viewer` می‌سازد؛ `manager` و `viewer` نقش قدیمی دارند و مجوز عملیاتی ندارند. برای محیط نمایشی واقعی، نقش‌ها را با `manage.py warehouse_roles` تخصیص دهید (در کد فعلی، ثبت سند افتتاحیه با نقش `manager` رد می‌شود).

---

## ۱۲. قراردادها و دام‌های رایج

- **متن‌ها فارسی و UTF-8** هستند؛ در PowerShell برای خواندن از `Get-Content -Encoding UTF8` استفاده کنید.
- **اعداد اعشاری** با `Decimal` و `decimal_places=3`؛ نمایش با فیلتر `qty`؛ ورودی فارسی با `normalize_number`.
- **تاریخ**: همیشه با `JalaliDateField`/`parse_jalali` بگیرید و با `format_jalali`/فیلتر `jalali` نمایش دهید؛ هرگز رشتهٔ شمسی را مستقیم در `DateField` نگذارید.
- **CSRF**: همهٔ فرم‌ها `{% csrf_token %}` دارند؛ ویوهای تغییردهنده `@require_POST` هستند.
- **پیام‌ها** با `django.contrib.messages` (session storage) و نمایش در `base.html`.
- **قالب‌ها** RTL هستند؛ کلاس‌های فرم (`form-input`, `form-select`, `form-check`) با `_apply_css` یا `_field.html` اعمال می‌شوند.
- **بدون فرانت‌اند جدا**: JS فقط بهبود UX است؛ اعتبارسنجی نهایی سمت سرور.
- **خط‌پایان**: Git هشدار CRLF می‌دهد؛ بی‌خطر است.
- **ادمین جنگو** فقط برای نگهداری است، نه مسیر عملیاتی اصلی.

### دستورهای پرکاربرد

```powershell
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py check
.\.venv\Scripts\python.exe manage.py seed_demo_data --reset
.\.venv\Scripts\python.exe manage.py warehouse_roles
.\.venv\Scripts\python.exe scripts\run_tests.py
```

---

## ۱۳. دستور پخت تغییرات (Recipe)

**افزودن فیلد به کالا:** `Item` → `makemigrations` → `ItemForm.fields/labels` →
`templates/inventory/item_form.html` (اگر لازم) → `item_detail/list` → تست `test_views`.

**افزودن دسته/طبقه‌بندی کالا:** `Category`/`Item.item_class` در `models.py` →
`inventory/forms.py` (`CategoryForm`, `ItemForm`) → `views.categories` + مسیر در `urls.py` →
قالب `category_form.html` → لینک در `context_processors.navigation` → تست `test_workflow`.

**تغییر گردش تبادل مشخصات:** `inventory/workflow.py` (`send_spec`/`confirm_spec`/`reject_spec`/`send_approvals`) →
`request_views.fields_for`/`queue`/`route_issues`/`signature_slots` → قالب‌های `workflow_detail.html` و
`request_print.html` (`spec_history`) → تست `test_workflow`.

**افزودن نوع سند جدید:** `DocumentType` + `DOCUMENT_NUMBER_PREFIX` → `DOC_TYPE_SLUGS` در `views.py` →
`DocumentHeaderForm` (فیلدهای اختصاصی) → `DocumentLineForm` (جهت/سریال) → `signed_quantity` →
`post_document` (قواعد) → قالب‌ها → تست `test_posting`.

**افزودن مرحلهٔ تأیید:** `RequestStatus` → `route()`/`process()` → `fields_for()`/`approvals()` →
`event()` recipients → قالب `workflow_detail` → تست `test_workflow`.

**افزودن گزارش:** ویو در `views.py` یا `request_views.py` → مسیر در `urls.py` →
قالب `report_*.html` → لینک در `context_processors.navigation` → تست.

**تغییر دسترسی:** `accounts/models.py` property → `decorators.py` → بررسی `services.assert_can_post` →
`context_processors` (منو) → `test_permissions`.
