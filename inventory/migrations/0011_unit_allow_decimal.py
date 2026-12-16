from django.db import migrations, models


INTEGER_UNIT_CODES = ["pcs", "pack", "roll", "pair", "set"]


def set_integer_units(apps, schema_editor):
    Unit = apps.get_model("inventory", "Unit")
    alias = schema_editor.connection.alias
    Unit.objects.using(alias).filter(code__in=INTEGER_UNIT_CODES).update(allow_decimal=False)


class Migration(migrations.Migration):

    dependencies = [
        ("inventory", "0010_goodsrequest_needed_period"),
    ]

    operations = [
        migrations.AddField(
            model_name="unit",
            name="allow_decimal",
            field=models.BooleanField(
                default=True,
                help_text="اگر خاموش باشد، مقدار این واحد باید عدد صحیح باشد.",
                verbose_name="اجازهٔ مقدار اعشاری",
            ),
        ),
        migrations.RunPython(set_integer_units, migrations.RunPython.noop),
    ]
