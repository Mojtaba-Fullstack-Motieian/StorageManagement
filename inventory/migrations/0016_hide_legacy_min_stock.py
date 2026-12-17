from decimal import Decimal

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("inventory", "0015_goods_returns")]

    operations = [
        migrations.AlterField(
            model_name="item",
            name="min_stock",
            field=models.DecimalField(decimal_places=3, default=Decimal("0"), editable=False, max_digits=14, verbose_name="حداقل موجودی"),
        ),
    ]
