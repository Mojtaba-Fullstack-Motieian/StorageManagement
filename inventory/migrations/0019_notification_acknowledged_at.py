from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("inventory", "0018_item_manufacturer_model_code_help")]

    operations = [
        migrations.AddField(
            model_name="notification",
            name="acknowledged_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
