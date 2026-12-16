from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("inventory", "0017_category_parent")]

    operations = [
        migrations.AlterField(
            model_name="item",
            name="manufacturer_model_code",
            field=models.CharField(
                blank=True,
                help_text="برای کالای تخصصی الزامی است. مدل محصول را مشخص می‌کند و ممکن است روی چند قطعه یکسان تکرار شود.",
                max_length=100,
                verbose_name="کد مدل سازنده",
            ),
        ),
    ]
