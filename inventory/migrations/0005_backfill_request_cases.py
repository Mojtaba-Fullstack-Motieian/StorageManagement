from django.core.management.color import no_style
from django.db import migrations


def backfill(apps, schema_editor):
    line_model = apps.get_model("inventory", "GoodsRequest")
    case_model = apps.get_model("inventory", "RequestCase")
    alias = schema_editor.connection.alias
    for line in line_model.objects.using(alias).iterator():
        case_model.objects.using(alias).create(
            pk=line.pk, requester_id=line.requester_id, created_at=line.created_at,
        )
        line_model.objects.using(alias).filter(pk=line.pk).update(case_id=line.pk)
    for statement in schema_editor.connection.ops.sequence_reset_sql(no_style(), [case_model]):
        schema_editor.execute(statement)


class Migration(migrations.Migration):
    dependencies = [("inventory", "0004_auditevent_signature_png_auditevent_signed_name_and_more")]
    operations = [migrations.RunPython(backfill)]
