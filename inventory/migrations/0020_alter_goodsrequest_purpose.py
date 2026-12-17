from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("inventory", "0019_notification_acknowledged_at")]

    operations = [
        migrations.AlterField(
            model_name="goodsrequest",
            name="purpose",
            field=models.CharField(
                blank=True,
                choices=[("loan", "امانت"), ("project", "پروژه")],
                default="",
                max_length=10,
                verbose_name="نوع استفاده",
            ),
        ),
    ]
