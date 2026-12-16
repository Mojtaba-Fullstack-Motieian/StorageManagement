from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("inventory", "0011_unit_allow_decimal"),
    ]

    operations = [
        migrations.AddField(
            model_name="item",
            name="condition",
            field=models.CharField(
                choices=[("new", "نو"), ("used", "دست دوم")],
                default="new",
                help_text="نو یا دست دوم بودن کالا؛ هنگام پاسخ به درخواست برای متقاضی نمایش داده می‌شود.",
                max_length=10,
                verbose_name="وضعیت کالا (نو/دست دوم)",
            ),
        ),
    ]
