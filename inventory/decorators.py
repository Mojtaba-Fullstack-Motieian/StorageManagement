"""کنترل دسترسی مبتنی بر نقش (سمت سرور)."""
from functools import wraps

from django.core.exceptions import PermissionDenied
from accounts.models import Role


def roles_required(*roles, message=None):
    """فقط نقش‌های مشخص‌شده اجازه دسترسی دارند."""

    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            user = request.user
            if not user.is_authenticated:
                raise PermissionDenied("برای انجام این کار باید وارد سامانه شوید.")
            allowed = user.is_active and user.role in roles
            if not allowed:
                raise PermissionDenied(message or "نقش شما اجازه انجام این کار را ندارد.")
            return view(request, *args, **kwargs)

        return wrapper

    return decorator


def not_viewer(view):
    """کاربر «فقط مشاهده» اجازه ثبت یا تغییر ندارد."""

    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            raise PermissionDenied("برای انجام این کار باید وارد سامانه شوید.")
        if request.user.is_viewer_only:
            raise PermissionDenied(
                "نقش شما «فقط مشاهده» است و امکان ثبت یا تغییر اطلاعات را ندارد."
            )
        return view(request, *args, **kwargs)

    return wrapper


stock_required = roles_required(Role.STOREKEEPER, Role.CEO)
