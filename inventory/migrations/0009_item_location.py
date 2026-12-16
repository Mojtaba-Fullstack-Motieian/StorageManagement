from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("inventory", "0008_unit_split_quantities"),
    ]

    operations = [
        migrations.AddField(
            model_name="item",
            name="location",
            field=models.CharField(
                blank=True,
                help_text="مکان نگهداری کالا در انبار؛ متن فارسی یا انگلیسی، با یا بدون عدد.",
                max_length=200,
                verbose_name="مکان کالا",
            ),
        ),
    ]
