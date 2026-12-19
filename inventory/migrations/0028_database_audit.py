from django.db import migrations


TRIGGER = "warehouse_record_change"
HISTORY = "warehouse_change_history"


def audit_tables(apps, schema_editor):
    models = apps.get_models(include_auto_created=True)
    names = {
        model._meta.db_table for model in models
        if model._meta.app_label in ("inventory", "accounts", "auth", "admin")
        and model._meta.can_migrate(schema_editor.connection)
    }
    with schema_editor.connection.cursor() as cursor:
        existing = set(schema_editor.connection.introspection.table_names(cursor))
    return sorted(names & existing)


def install_audit(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return

    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SELECT current_schema()")
        schema = schema_editor.quote_name(cursor.fetchone()[0])
    history = f"{schema}.{HISTORY}"
    function = f"{schema}.{TRIGGER}"
    schema_editor.execute(f"""
        CREATE TABLE {history} (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            occurred_at timestamptz NOT NULL,
            transaction_id bigint NOT NULL,
            table_name text NOT NULL,
            row_id text,
            operation text NOT NULL CHECK (operation IN ('INSERT', 'UPDATE', 'DELETE', 'TRUNCATE')),
            actor jsonb,
            database_user text NOT NULL,
            before_data jsonb,
            after_data jsonb,
            changed_fields text[]
        )
    """)
    schema_editor.execute(f"CREATE INDEX ON {history} (table_name, row_id, id)")
    schema_editor.execute(f"CREATE INDEX ON {history} (occurred_at, id)")
    schema_editor.execute(f"""
        CREATE FUNCTION {function}() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog AS $body$
        DECLARE
            previous_row jsonb;
            next_row jsonb;
            fields text[];
            excluded_fields text[] := ARRAY['password', 'signature_png'];
        BEGIN
            IF TG_OP IN ('UPDATE', 'DELETE') THEN
                previous_row := to_jsonb(OLD);
            END IF;
            IF TG_OP IN ('UPDATE', 'INSERT') THEN
                next_row := to_jsonb(NEW);
            END IF;
            IF TG_OP = 'UPDATE' THEN
                IF previous_row = next_row THEN
                    RETURN NULL;
                END IF;
                SELECT array_agg(field ORDER BY field) INTO fields
                FROM jsonb_object_keys(next_row) AS keys(field)
                WHERE previous_row -> field IS DISTINCT FROM next_row -> field;
            END IF;
            INSERT INTO {history} (
                occurred_at, transaction_id, table_name, row_id, operation, actor,
                database_user, before_data, after_data, changed_fields
            ) VALUES (
                clock_timestamp(), txid_current(), TG_TABLE_NAME,
                coalesce(next_row ->> 'id', previous_row ->> 'id'), TG_OP,
                nullif(current_setting('warehouse.audit_actor', true), '')::jsonb,
                session_user, previous_row - excluded_fields, next_row - excluded_fields, fields
            );
            RETURN NULL;
        END
        $body$
    """)
    for name in audit_tables(apps, schema_editor):
        table = schema_editor.quote_name(name)
        schema_editor.execute(f"""
            CREATE TRIGGER {TRIGGER} AFTER INSERT OR UPDATE OR DELETE ON {table}
            FOR EACH ROW EXECUTE FUNCTION {function}()
        """)
        schema_editor.execute(f"""
            CREATE TRIGGER {TRIGGER}_truncate AFTER TRUNCATE ON {table}
            FOR EACH STATEMENT EXECUTE FUNCTION {function}()
        """)


def uninstall_audit(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    for name in audit_tables(apps, schema_editor):
        table = schema_editor.quote_name(name)
        schema_editor.execute(f"DROP TRIGGER IF EXISTS {TRIGGER}_truncate ON {table}")
        schema_editor.execute(f"DROP TRIGGER IF EXISTS {TRIGGER} ON {table}")
    schema_editor.execute(f"DROP FUNCTION {TRIGGER}()")
    schema_editor.execute(f"DROP TABLE {HISTORY}")


class Migration(migrations.Migration):
    dependencies = [
        ("inventory", "0027_pending_purchase_item"),
        ("accounts", "0007_alter_user_role"),
        ("admin", "0003_logentry_add_action_flag_choices"),
    ]

    operations = [migrations.RunPython(install_audit, uninstall_audit)]
