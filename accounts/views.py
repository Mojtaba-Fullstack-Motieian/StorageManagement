"""نمایش‌های ورود و مدیریت کاربران."""
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.core.mail import send_mail
from django.db import models, transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from . import bale
from .forms import MyAccountPhoneForm, UserForm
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
        if previous and not user.is_active:
            from inventory.models import Clearance
            Clearance.objects.filter(employee=user).delete()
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
    form = MyAccountPhoneForm(
        request.POST or None,
        user=user,
        initial={"phone": user.phone},
    )
    if request.method == "POST" and form.is_valid():
        user.phone = form.cleaned_data["phone"]
        user.save(update_fields=["phone"])
        messages.success(request, "شماره موبایل شما با موفقیت ذخیره شد.")
        return redirect("accounts:my_account")

    return render(
        request,
        "accounts/my_account.html",
        {
            "form": form,
            "bale_bot_username": bale.get_bot_username(),
            "bale_configured": bool(bale.get_bot_token()),
            "bale_link_code": request.session.get("bale_link_code", ""),
        },
    )


@login_required
@require_http_methods(["POST"])
def bale_link_start(request):
    code = bale.make_link_code(request.user.pk)
    request.session["bale_link_code"] = code
    messages.info(
        request,
        f"کد اتصال «{code}» ساخته شد. این کد را به ربات بله ارسال کنید و سپس دکمه «بررسی اتصال بله» را بزنید.",
    )
    return redirect("accounts:my_account")


@login_required
@require_http_methods(["POST"])
def bale_link_verify(request):
    code = request.session.get("bale_link_code")
    if not code:
        messages.error(request, "ابتدا دکمه «دریافت کد اتصال بله» را بزنید.")
        return redirect("accounts:my_account")
    chat_id = bale.find_chat_id_for_code(code)
    if not chat_id:
        messages.warning(
            request,
            "هنوز پیامی با این کد در ربات بله پیدا نشد. مطمئن شوید کد را دقیق به ربات فرستاده‌اید و دوباره امتحان کنید.",
        )
        return redirect("accounts:my_account")
    request.user.bale_chat_id = chat_id
    request.user.bale_verified = True
    request.user.save(update_fields=["bale_chat_id", "bale_verified"])
    request.session.pop("bale_link_code", None)
    bale.send_bale_message(chat_id, f"حساب کاربری «{request.user.username}» با موفقیت به سامانه انبار متصل شد.")
    messages.success(request, "حساب بله شما با موفقیت متصل و تایید شد.")
    return redirect("accounts:my_account")


@require_http_methods(["GET", "POST"])
def bale_password_reset(request):
    if request.method == "POST":
        identifier = (request.POST.get("username") or "").strip()
        user = (
            User.objects.filter(
                is_active=True, bale_verified=True
            )
            .filter(
                models.Q(username__iexact=identifier) | models.Q(phone=identifier)
            )
            .exclude(bale_chat_id="")
            .first()
        )
        if user:
            code, token = bale.generate_otp_token(user.pk)
            ok, err = bale.send_bale_message(
                user.bale_chat_id,
                f"کد تغییر رمز عبور سامانه انبار: {code}\n(این کد تا ۱۰ دقیقه معتبر است)",
            )
            if not ok:
                messages.error(request, f"خطا در ارسال پیام به بله: {err}")
                return redirect("accounts:bale_password_reset")
            request.session["bale_reset_uid"] = user.pk
            request.session["bale_reset_token"] = token
        messages.info(
            request,
            "اگر نام کاربری معتبر و متصل به بله باشد، کد ۶ رقمی به پیام‌رسان بله ارسال شد.",
        )
        return redirect("accounts:bale_password_reset_confirm")
    return render(request, "accounts/bale_password_reset.html")


@require_http_methods(["GET", "POST"])
def bale_password_reset_confirm(request):
    uid = request.session.get("bale_reset_uid")
    token = request.session.get("bale_reset_token")
    if not uid or not token:
        messages.error(request, "درخواست تغییر رمز فعال نیست. لطفاً دوباره شروع کنید.")
        return redirect("accounts:bale_password_reset")
    if request.method == "POST":
        code = (request.POST.get("code") or "").strip()
        pw1 = request.POST.get("new_password1") or ""
        pw2 = request.POST.get("new_password2") or ""
        if not bale.verify_otp_token(token, uid, code):
            messages.error(request, "کد تایید نامعتبر یا منقضی شده است.")
        elif len(pw1) < 6:
            messages.error(request, "رمز عبور جدید باید حداقل ۶ کاراکتر باشد.")
        elif pw1 != pw2:
            messages.error(request, "رمز عبور جدید و تکرار آن یکسان نیستند.")
        else:
            user = get_object_or_404(User, pk=uid, is_active=True)
            user.set_password(pw1)
            user.save(update_fields=["password"])
            request.session.pop("bale_reset_uid", None)
            request.session.pop("bale_reset_token", None)
            messages.success(request, "رمز عبور شما با موفقیت تغییر کرد. اکنون وارد شوید.")
            return redirect("accounts:login")
    return render(request, "accounts/bale_password_reset_confirm.html")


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
