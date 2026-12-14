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
| `inventory/workflow.py` | **گردش درخواست کالا**: `audit`, `event`, `transition`, `route`, `process` (match/purchase/approve/reject/refer/deliver/refresh) |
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

اول این جدول را ببینید؛ فقط ستون «بخوانید» را باز کنید.

| اگر وظیفه این است... | بخوانید | معمولاً لازم نیست |
| --- | --- | --- |
| تغییر موجودی/ثبت سند/قواعد انبار | `inventory/services.py`, `inventory/models.py` (بخش `Document*`, `ItemBalance`, `StockLedgerEntry`) | کل `views.py` |
| افزودن/تغییر فیلد کالا | `inventory/models.py` (`Item`), `inventory/forms.py` (`ItemForm`), `templates/inventory/item_form.html`, `inventory/migrations/` | `workflow.py` |
| تغییر فرم سند یا ردیف‌ها | `inventory/forms.py` (`Document*`), `inventory/views.py` (`document_create/edit/confirm`), `static/js/document_form.js`, `templates/inventory/document_form.html` | `request_views.py` |
| تغییر گردش تأیید درخواست | `inventory/workflow.py`, `inventory/request_views.py` (`fields_for`, `detail`, `queue`), `inventory/models.py` (`GoodsRequest`, `RequestStatus`) | `services.py` (مگر ثبت خروج) |
| تغییر کارتابل/فهرست‌ها | `inventory/request_views.py` (`queue`, `line_scope`, `approvals`) + قالب `workflow_list.html` | مدل‌ها |
| تغییر نقش‌ها/دسترسی | `accounts/models.py`, `inventory/decorators.py`, `inventory/context_processors.py`, تست `test_permissions.py` | قالب‌ها |
| تغییر امضا/چاپ فرم | `accounts/signatures.py`, `inventory/request_views.py` (`signature_slots`, `print_case`), `templates/inventory/request_print.html` | `services.py` |
| تغییر تاریخ شمسی | `inventory/jalali.py`, `inventory/forms.py` (`JalaliDateField`), فیلتر `wms_extras.jalali` | — |
| تغییر گزارش‌ها | `inventory/views.py` (`report_stock`, `report_movements`), `inventory/request_views.py` (`events`) | `workflow.py` |
| تغییر منو/چیدمان | `inventory/context_processors.py`, `templates/base.html`, `static/css/app.css` | — |
| تغییر راه‌اندازی/تست/DB | `scripts/*`, `config/settings.py`, `requirements*.txt` | کد دامنه |
| افزودن مسیر جدید | `inventory/urls.py` یا `accounts/urls.py` + ویو + قالب | — |

**ترتیب مطالعهٔ پیشنهادی برای هر وظیفهٔ دامنه‌ای:** `models.py` → `services.py`/`workflow.py` → ویو مربوطه → قالب → تست مربوطه.

---

## ۴. مدل داده (خلاصهٔ عملی)

### موجودیت‌ها

| مدل | نکتهٔ کلیدی |
| --- | --- |
| `Item` | کالا؛ `internal_code` یکتا؛ `tracking_mode` = `bulk` یا `serial`؛ `approval_policy` = `none`/`middle`/`both`؛ `policy_version` |
| `ItemBalance` | یک‌به‌یک با `Item`؛ **تنها منبع موجودی**؛ قید DB `quantity >= 0` |
| `ItemUnit` | قطعهٔ فیزیکی کالای سریال‌دار؛ `internal_id` یکتا؛ `status` = `in_stock`/`issued` |
| `Document` | سرصفحهٔ سند؛ `doc_type` = `opening`/`receipt`/`issue`/`adjustment`؛ `status` = `draft`/`posted`؛ `submission_token` یکتا |
| `DocumentLine` | قلم سند؛ `effective_quantity()` و `signed_quantity()` منطق مقدار/جهت را دارند |
| `DocumentLineUnit` | اتصال قلم به قطعه‌ها (ورود: `serial_number`؛ خروج: `unit`) |
| `StockLedgerEntry` | دفتر گردش تغییرناپذیر؛ `quantity_delta` + `balance_after` |
| `DocumentSequence` | شمارندهٔ شمارهٔ سند به تفکیک نوع (قفل ردیف) |
| `GoodsRequest` | یک قلم درخواست؛ `status` (`RequestStatus`)؛ `revision`؛ `policy`/`policy_version` |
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

---

## ۵. گردش درخواست کالا (ماشین وضعیت)

وضعیت‌ها (`RequestStatus`): `new` → `route` → `middle` → `ceo` → `ready` → `delivered`؛
انشعاب‌ها: `rejected`، `purchased`.

```
employee: ثبت درخواست (RequestCase + GoodsRequest[])
        │  (امضا اجباری؛ پروژه و تسک اجباری)
        ▼
      new ──(storekeeper: match)──► middle ──(middle approve)──► ready ──(storekeeper deliver)──► delivered
        │                              │
        │                              └─(policy=both یا purchase)──► ceo ──(ceo approve)──► ready / purchased
        │
        ├─(storekeeper: purchase)──► middle ──► ceo ──► purchased
        └─(بدون مسیر کامل)────────► route  (نیازمند تعیین مسیر)
```

### اقدام‌ها در `workflow.process(pk, actor, action, data)`

| action | چه کسی | اثر |
| --- | --- | --- |
| `match` | انباردار | اتصال کالا + انتخاب `policy`؛ مسیریابی |
| `purchase` | انباردار | تبدیل به خرید؛ همیشه `policy=both`؛ نیاز به دلیل |
| `approve` | مدیر میانی/مدیرعاملِ همان مرحله | رفتن به مرحلهٔ بعد یا `ready`/`purchased` |
| `reject` | همان تأییدکننده | `rejected` + دلیل اجباری |
| `refer` | انباردار | ارجاع مجدد (فقط از `route`/`middle`/`ceo`) |
| `deliver` | انباردار | ساخت سند `issue` + `post_document` اتمی → `delivered` |
| `refresh` | انباردار | بازبینی نسخهٔ سیاست کالا بدون تحویل |

نکات:

- `route()` مقدار `revision` را +۱ می‌کند و `middle`/`ceo` را از کاربران فعال انتخاب می‌کند؛ اگر تأییدکنندهٔ واجد شرایط نباشد وضعیت `route` می‌ماند.
- `process` همیشه `GoodsRequest` و `User` را با `select_for_update` قفل می‌کند و `action` را با وضعیت فعلی تطبیق می‌دهد.
- `event()` یک `AuditEvent` می‌سازد و در صورت `visible` اعلان‌ها را برای ذی‌نفعان (`requester`, `middle`, `ceo`, انبارداران) می‌سازد.
- امضای هر اقدام از `actor.signature_png` snapshot می‌شود؛ بدون امضا `ValidationError`.
- `signature_slots()` در `request_views.py` امضاها را به چهار جای فرم چاپی (متقاضی/سرپرست اجرایی/مدیرعامل/انباردار) نگاشت می‌کند.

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

**افزودن نوع سند جدید:** `DocumentType` + `DOCUMENT_NUMBER_PREFIX` → `DOC_TYPE_SLUGS` در `views.py` →
`DocumentHeaderForm` (فیلدهای اختصاصی) → `DocumentLineForm` (جهت/سریال) → `signed_quantity` →
`post_document` (قواعد) → قالب‌ها → تست `test_posting`.

**افزودن مرحلهٔ تأیید:** `RequestStatus` → `route()`/`process()` → `fields_for()`/`approvals()` →
`event()` recipients → قالب `workflow_detail` → تست `test_workflow`.

**افزودن گزارش:** ویو در `views.py` یا `request_views.py` → مسیر در `urls.py` →
قالب `report_*.html` → لینک در `context_processors.navigation` → تست.

**تغییر دسترسی:** `accounts/models.py` property → `decorators.py` → بررسی `services.assert_can_post` →
`context_processors` (منو) → `test_permissions`.
