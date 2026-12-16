from django.db import migrations, models


def copy_needed_on(apps, schema_editor):
    GoodsRequest = apps.get_model("inventory", "GoodsRequest")
    alias = schema_editor.connection.alias
    for req in GoodsRequest.objects.using(alias).exclude(needed_on__isnull=True):
        req.needed_from = req.needed_on
        req.needed_to = req.needed_on
        req.save(using=alias, update_fields=["needed_from", "needed_to"])


class Migration(migrations.Migration):

    dependencies = [
        ("inventory", "0009_item_location"),
    ]

    operations = [
        migrations.AddField(
            model_name="goodsrequest",
            name="needed_from",
            field=models.DateField(null=True, verbose_name="نیاز از تاریخ"),
        ),
        migrations.AddField(
            model_name="goodsrequest",
            name="needed_to",
            field=models.DateField(null=True, verbose_name="نیاز تا تاریخ"),
        ),
        migrations.RunPython(copy_needed_on, migrations.RunPython.noop),
        migrations.RemoveField(
            model_name="goodsrequest",
            name="needed_on",
        ),
    ]
