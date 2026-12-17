import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("inventory", "0013_item_loan"),
    ]

    operations = [
        migrations.CreateModel(
            name="ItemImage",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("image", models.FileField(upload_to="item_images/%Y/%m/", verbose_name="فایل تصویر")),
                ("created_at", models.DateTimeField(auto_now_add=True, verbose_name="زمان بارگذاری")),
                (
                    "item",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="images",
                        to="inventory.item",
                        verbose_name="کالا",
                    ),
                ),
                (
                    "uploaded_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                        verbose_name="بارگذاری‌کننده",
                    ),
                ),
            ],
            options={
                "verbose_name": "تصویر کالا",
                "verbose_name_plural": "تصاویر کالا",
                "ordering": ("-created_at", "-pk"),
            },
        ),
    ]
