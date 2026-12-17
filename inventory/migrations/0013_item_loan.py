from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("inventory", "0012_item_condition"),
    ]

    operations = [
        migrations.AddField(
            model_name="item",
            name="is_loan",
            field=models.BooleanField(
                default=False,
                help_text="اگر کالا امانتی است، منبع امانت هم ثبت می‌شود و برای متقاضی و تأییدکنندگان نمایش داده می‌شود.",
                verbose_name="امانت است؟",
            ),
        ),
        migrations.AddField(
            model_name="item",
            name="loan_source",
            field=models.CharField(
                blank=True,
                help_text="نام شخص یا سازمانی که کالا از آن امانت گرفته شده است.",
                max_length=200,
                verbose_name="امانت از کجا",
            ),
        ),
    ]
