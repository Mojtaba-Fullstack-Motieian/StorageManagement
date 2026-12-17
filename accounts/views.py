"""نمایش‌های ورود و مدیریت کاربران."""
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.core.mail import send_mail
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from .forms import MyAccountEmailForm, UserForm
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


EMAIL_VERIFY_SALT = "accounts.email_verify"


@login_required
@require_http_methods(["GET", "POST"])
def my_account(request):
    user = request.user
    form = MyAccountEmailForm(
        request.POST or None,
        user=user,
        initial={"email": user.email},
    )
    if request.method == "POST" and form.is_valid():
        new_email = form.cleaned_data["email"]
        if new_email != (user.email or "").lower() or not user.email_verified:
            user.email = new_email
            user.email_verified = False
            user.save(update_fields=["email", "email_verified"])
            token = signing.dumps(
                {"uid": user.pk, "email": new_email},
                salt=EMAIL_VERIFY_SALT,
            )
            verify_url = request.build_absolute_uri(
                reverse("accounts:verify_email", args=[token])
            )
            send_mail(
                subject="تایید ایمیل حساب کاربری انبار",
                message=(
                    f"سلام {user.display_name}،\n\n"
                    "برای تایید ایمیل خود در سامانه انبار روی لینک زیر کلیک کنید:\n"
                    f"{verify_url}\n\n"
                    "این لینک تا ۲۴ ساعت معتبر است."
                ),
                from_email=settings.DEFAULT_FROM_EMAIL,
                recipient_list=[new_email],
                fail_silently=False,
            )
            messages.success(
                request,
                f"لینک تایید به ایمیل «{new_email}» ارسال شد. لطفاً ایمیل خود را بررسی کنید.",
            )
        else:
            messages.info(request, "این ایمیل قبلاً تایید شده است.")
        return redirect("accounts:my_account")

    return render(request, "accounts/my_account.html", {"form": form})


@login_required
def verify_email(request, token):
    try:
        data = signing.loads(token, salt=EMAIL_VERIFY_SALT, max_age=86400)
    except signing.SignatureExpired:
        messages.error(request, "لینک تایید ایمیل منقضی شده است. لطفاً دوباره درخواست دهید.")
        return redirect("accounts:my_account")
    except signing.BadSignature:
        messages.error(request, "لینک تایید ایمیل نامعتبر است.")
        return redirect("accounts:my_account")

    if data.get("uid") != request.user.pk:
        messages.error(request, "این لینک متعلق به حساب کاربری دیگری است.")
        return redirect("accounts:my_account")

    email = (data.get("email") or "").lower()
    if email != (request.user.email or "").lower():
        messages.error(request, "ایمیل شما تغییر کرده است؛ لطفاً دوباره لینک تایید بگیرید.")
        return redirect("accounts:my_account")

    if not request.user.email_verified:
        request.user.email_verified = True
        request.user.save(update_fields=["email_verified"])
    messages.success(request, "ایمیل شما با موفقیت تایید شد.")
    return redirect("accounts:my_account")
