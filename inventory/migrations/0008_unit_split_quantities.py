import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


DEFAULT_UNITS = [
    ("pcs", "عدد"),
    ("m", "متر"),
    ("kg", "کیلوگرم"),
    ("l", "لیتر"),
    ("pack", "بسته"),
    ("roll", "رول"),
    ("pair", "جفت"),
    ("set", "ست"),
]


def seed_units(apps, schema_editor):
    Unit = apps.get_model("inventory", "Unit")
    alias = schema_editor.connection.alias
    for code, name in DEFAULT_UNITS:
        Unit.objects.using(alias).get_or_create(code=code, defaults={"name": name})


class Migration(migrations.Migration):

    dependencies = [
        ("inventory", "0007_goodsrequest_requester_note_goodsrequest_spec_round_and_more"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="Unit",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(max_length=50, unique=True, verbose_name="نام واحد")),
                ("code", models.CharField(blank=True, editable=False, help_text="به‌صورت خودکار توسط سامانه اختصاص می‌یابد.", max_length=30, unique=True, verbose_name="کد واحد")),
                ("is_active", models.BooleanField(default=True, verbose_name="فعال")),
                ("created_at", models.DateTimeField(auto_now_add=True, verbose_name="زمان ایجاد")),
                ("created_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="units_created", to=settings.AUTH_USER_MODEL, verbose_name="ثبت‌کننده")),
            ],
            options={
                "verbose_name": "واحد شمارش",
                "verbose_name_plural": "واحدهای شمارش",
                "ordering": ["name"],
            },
        ),
        migrations.AddField(
            model_name="goodsrequest",
            name="available_quantity",
            field=models.DecimalField(decimal_places=3, default=0, max_digits=14, verbose_name="مقدار قابل تأمین از موجودی"),
        ),
        migrations.AddField(
            model_name="goodsrequest",
            name="shortfall_quantity",
            field=models.DecimalField(decimal_places=3, default=0, max_digits=14, verbose_name="مقدار ناموجود (پیشنهاد خرید)"),
        ),
        migrations.AlterField(
            model_name="item",
            name="unit",
            field=models.CharField(default="pcs", max_length=30, verbose_name="واحد شمارش"),
        ),
        migrations.AlterField(
            model_name="goodsrequest",
            name="status",
            field=models.CharField(choices=[("new", "در انتظار بررسی انبار"), ("route", "نیازمند تعیین مسیر تأیید"), ("spec_draft", "در انتظار ارسال مشخصات توسط انبار"), ("spec_review", "در انتظار تأیید مشخصات توسط متقاضی"), ("spec_rejected", "مشخصات رد شد؛ در انتظار اقدام انبار"), ("spec_confirmed", "تأیید متقاضی؛ در انتظار ارسال برای مجوز"), ("split_review", "پیشنهاد تأمین جزئی؛ در انتظار تأیید متقاضی"), ("split_rejected", "پیشنهاد تأمین جزئی رد شد؛ در انتظار اقدام انبار"), ("split_confirmed", "تأیید متقاضی؛ در انتظار ارسال برای مجوز"), ("purchase_middle", "درخواست خرید در انتظار تأیید مدیر میانی"), ("middle", "در انتظار تأیید مدیر میانی"), ("ceo", "در انتظار تأیید مدیرعامل"), ("ready", "آماده تحویل"), ("delivered", "تحویل شد"), ("rejected", "رد شد"), ("purchased", "درخواست خرید تأیید شد")], db_index=True, default="new", max_length=20),
        ),
        migrations.RunPython(seed_units, migrations.RunPython.noop),
    ]
