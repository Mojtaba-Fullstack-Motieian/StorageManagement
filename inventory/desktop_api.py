import json

from django.contrib.auth import authenticate, login, logout
from django.http import JsonResponse
from django.middleware.csrf import get_token
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from accounts.models import Role
from .models import Notification


ROLES = (Role.EMPLOYEE, Role.MIDDLE, Role.CEO, Role.STOREKEEPER)


def unauthorized(request):
    return not request.user.is_authenticated or request.user.role not in ROLES


@never_cache
@require_http_methods(["GET", "POST", "DELETE"])
def session(request):
    if request.method == "GET":
        return JsonResponse({"csrf_token": get_token(request), "authenticated": not unauthorized(request)})
    if request.method == "DELETE":
        logout(request)
        return JsonResponse({"ok": True})
    try:
        data = json.loads(request.body)
        username, password = data["username"], data["password"]
        if not isinstance(username, str) or not isinstance(password, str):
            raise ValueError
    except (ValueError, KeyError, TypeError):
        return JsonResponse({"error": "invalid_request"}, status=400)
    user = authenticate(request, username=username, password=password)
    if user is None or user.role not in ROLES:
        return JsonResponse({"error": "invalid_credentials"}, status=401)
    login(request, user)
    return JsonResponse({"ok": True, "csrf_token": get_token(request)})


@never_cache
@require_http_methods(["GET"])
def notifications(request):
    if unauthorized(request):
        return JsonResponse({"error": "authentication_required"}, status=401)
    pending = Notification.objects.filter(recipient=request.user, acknowledged_at__isnull=True)
    rows = pending.select_related("event").order_by("pk")[:100]
    try:
        after_id = int(request.GET.get("after_id", 0))
        if after_id < 0:
            raise ValueError
    except ValueError:
        return JsonResponse({"error": "invalid_after_id"}, status=400)
    return JsonResponse({"count": pending.count(), "latest_id": pending.order_by("-pk").values_list("pk", flat=True).first(), "new_count": pending.filter(pk__gt=after_id).count(), "notifications": [
        {"id": row.pk, "at": row.event.at.isoformat(), "record": row.event.record, "message": row.event.status_label}
        for row in rows
    ]})


@never_cache
@require_http_methods(["POST"])
def acknowledge(request, pk):
    if unauthorized(request):
        return JsonResponse({"error": "authentication_required"}, status=401)
    updated = Notification.objects.filter(pk=pk, recipient=request.user).update(acknowledged_at=timezone.now())
    if not updated:
        return JsonResponse({"error": "not_found"}, status=404)
    return JsonResponse({"ok": True})
