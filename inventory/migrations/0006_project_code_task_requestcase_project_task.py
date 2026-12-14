import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def backfill_project_codes(apps, schema_editor):
    Project = apps.get_model("inventory", "Project")
    alias = schema_editor.connection.alias
    for project in Project.objects.using(alias).filter(code__isnull=True):
        project.code = f"PRJ-{project.pk}"
        project.save(using=alias, update_fields=["code"])


class Migration(migrations.Migration):

    dependencies = [
        ("inventory", "0005_backfill_request_cases"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="project",
            name="code",
            field=models.CharField(max_length=50, null=True, verbose_name="کد پروژه"),
        ),
        migrations.AddField(
            model_name="project",
            name="created_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="projects_created",
                to=settings.AUTH_USER_MODEL,
                verbose_name="ثبت‌کننده",
            ),
        ),
        migrations.RunPython(backfill_project_codes, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="project",
            name="code",
            field=models.CharField(max_length=50, unique=True, verbose_name="کد پروژه"),
        ),
        migrations.AlterModelOptions(
            name="project",
            options={"ordering": ["name"], "verbose_name": "پروژه", "verbose_name_plural": "پروژه‌ها"},
        ),
        migrations.CreateModel(
            name="Task",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(max_length=200, verbose_name="نام تسک")),
                ("is_active", models.BooleanField(default=True, verbose_name="فعال")),
                ("created_at", models.DateTimeField(auto_now_add=True, verbose_name="زمان ایجاد")),
                (
                    "created_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="tasks_created",
                        to=settings.AUTH_USER_MODEL,
                        verbose_name="ثبت‌کننده",
                    ),
                ),
                (
                    "project",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="tasks",
                        to="inventory.project",
                        verbose_name="پروژه",
                    ),
                ),
            ],
            options={
                "verbose_name": "تسک",
                "verbose_name_plural": "تسک‌ها",
                "ordering": ["project__name", "name"],
                "constraints": [
                    models.UniqueConstraint(
                        fields=("project", "name"), name="unique_task_name_per_project"
                    )
                ],
            },
        ),
        migrations.AddField(
            model_name="requestcase",
            name="project",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="requests",
                to="inventory.project",
                verbose_name="پروژه",
            ),
        ),
        migrations.AddField(
            model_name="requestcase",
            name="task",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="requests",
                to="inventory.task",
                verbose_name="تسک",
            ),
        ),
    ]
