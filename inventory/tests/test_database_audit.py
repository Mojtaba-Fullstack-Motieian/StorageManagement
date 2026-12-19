from unittest import skipUnless

from django.contrib.auth import get_user_model
from django.db import connection, transaction
from django.test import TestCase


@skipUnless(connection.vendor == "postgresql", "Database audit requires PostgreSQL")
class DatabaseAuditTests(TestCase):
    def test_direct_writes_and_rollback_with_password_redaction(self):
        user_model = get_user_model()
        account = user_model.objects.create_user("audit-subject", password="example")
        user_model.objects.filter(pk=account.pk).update(password="replacement")
        with transaction.atomic():
            user_model.objects.filter(pk=account.pk).update(first_name="Rolled back")
            transaction.set_rollback(True)
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM accounts_user WHERE id = %s", [account.pk])
            cursor.execute(
                """
                SELECT operation, actor, changed_fields,
                       coalesce(before_data ? 'password', false)
                       OR coalesce(after_data ? 'password', false)
                FROM warehouse_change_history
                WHERE table_name = 'accounts_user' AND row_id = %s ORDER BY id
                """,
                [str(account.pk)],
            )
            self.assertEqual(cursor.fetchall(), [
                ("INSERT", None, None, False),
                ("UPDATE", None, ["password"], False),
                ("DELETE", None, None, False),
            ])
