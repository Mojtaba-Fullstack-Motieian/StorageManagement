from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("inventory", "0026_warehouse_controls")]

    operations = [
        migrations.AddField(
            model_name="goodsrequest",
            name="pending_item_data",
            field=models.JSONField(blank=True, default=dict, editable=False),
        ),
        migrations.AddField(
            model_name="goodsrequest",
            name="purchase_quantity",
            field=models.DecimalField(blank=True, decimal_places=3, max_digits=14, null=True),
        ),
    ]
