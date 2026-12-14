"""نمایش‌های ورود و مدیریت کاربران."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods

from .forms import UserForm
from .models import Role, User
from inventory.workflow import audit


def managed_users(actor):
    if actor.role == Role.CEO:
        return User.objects.filter(role=Role.MIDDLE, is_superuser=False, is_staff=False)
    return User.objects.filter(role=Role.EMPLOYEE, supervisor=actor, is_superuser=False, is_staff=False)


def manager_required(user):
    if not user.is_authenticated or not user.can_manage_users:
        raise PermissionDenied("دسترسی به مدیریت کاربران فقط برای نقش «مدیر» مجاز است.")


@login_required
def user_list(request):
    manager_required(request.user)
    users = managed_users(request.user).order_by("username")
    return render(request, "accounts/user_list.html", {
        "users": users, "employees": User.objects.filter(role=Role.EMPLOYEE) if request.user.role == Role.CEO else None,
        "managers": users.filter(is_active=True),
    })


@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def user_create(request):
    manager_required(request.user)
    actor = request.user
    user = User(role=Role.MIDDLE if actor.role == Role.CEO else Role.EMPLOYEE,
                supervisor=None if actor.role == Role.CEO else actor)
    form = UserForm(request.POST or None, instance=user)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        audit(actor, "account_created", f"USER-{user.pk}", details={"role": user.role, "supervisor": user.supervisor_id, "active": user.is_active})
        messages.success(request, f"کاربر «{user.display_name}» با نقش {user.role_label} ساخته شد.")
        return redirect("accounts:user_list")
    return render(request, "accounts/user_form.html", {"form": form, "title": "کاربر جدید"})


@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def user_edit(request, pk):
    manager_required(request.user)
    user = get_object_or_404(managed_users(request.user).select_for_update(), pk=pk)
    previous = user.is_active
    form = UserForm(request.POST or None, instance=user)
    if request.method == "POST" and form.is_valid():
        form.save()
        audit(request.user, "account_deactivated" if previous and not user.is_active else "account_updated",
              f"USER-{user.pk}", details={"before": previous, "after": user.is_active})
        messages.success(request, "تغییرات کاربر ذخیره شد.")
        return redirect("accounts:user_list")
    return render(
        request,
        "accounts/user_form.html",
        {"form": form, "title": f"ویرایش کاربر {user.display_name}"},
    )


@login_required
@require_http_methods(["POST"])
@transaction.atomic
def transfer(request):
    if request.user.role != Role.CEO:
        raise PermissionDenied
    employee = get_object_or_404(User.objects.select_for_update(), pk=request.POST.get("employee", "").strip() if request.POST.get("employee", "").isdigit() else None, role=Role.EMPLOYEE)
    manager = get_object_or_404(managed_users(request.user).filter(is_active=True), pk=request.POST.get("manager", "") if request.POST.get("manager", "").isdigit() else None)
    before = employee.supervisor_id
    employee.supervisor = manager
    employee.save(update_fields=["supervisor"])
    audit(request.user, "supervisor_changed", f"USER-{employee.pk}", details={"before": before, "after": manager.pk})
    return redirect("accounts:user_list")
