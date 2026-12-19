import json

from django.db import DatabaseError, connection


class DatabaseAuditActorMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if connection.vendor != "postgresql" or not request.user.is_authenticated:
            return self.get_response(request)

        user = request.user
        actor = json.dumps({"id": user.pk, "username": user.get_username(), "role": user.role})
        with connection.cursor() as cursor:
            cursor.execute("SELECT set_config('warehouse.audit_actor', %s, false)", [actor])
        try:
            return self.get_response(request)
        finally:
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT set_config('warehouse.audit_actor', '', false)")
            except DatabaseError:
                connection.close()
                raise
