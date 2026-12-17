import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("inventory", "0014_itemimage"),
    ]

    operations = [
        migrations.AddField(
            model_name="goodsrequest",
            name="purpose",
            field=models.CharField(blank=True, choices=[("loan", "امانت"), ("project", "نصب در پروژه")], default="", max_length=10, verbose_name="نوع استفاده"),
        ),
        migrations.CreateModel(
            name="GoodsReturn",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("quantity", models.DecimalField(decimal_places=3, max_digits=14, verbose_name="مقدار مرجوعی")),
                ("reason", models.TextField(blank=True, verbose_name="دلیل مرجوعی")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("approved_at", models.DateTimeField(blank=True, null=True)),
                ("approved_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="approved_returns", to=settings.AUTH_USER_MODEL)),
                ("document", models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="goods_return", to="inventory.document")),
                ("goods_request", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="returns", to="inventory.goodsrequest")),
                ("units", models.ManyToManyField(blank=True, related_name="goods_returns", to="inventory.itemunit")),
            ],
            options={"constraints": [models.CheckConstraint(condition=models.Q(("quantity__gt", 0)), name="positive_goods_return_quantity")]},
        ),
    ]
