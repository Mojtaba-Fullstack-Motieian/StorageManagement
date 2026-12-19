from django import forms
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from django.utils import timezone

from accounts.models import Role, User
from .models import CustodyUse, Notification, RequestPurpose, RequestStatus
from .return_views import ReturnForm, custody_totals
from .workflow import audit, event


def manager_for(req):
    if req.holder.supervisor_id and req.holder.supervisor.is_active:
        return req.holder.supervisor
    return User.objects.filter(role=Role.CEO, is_active=True).exclude(pk=req.holder_id).first()


def pending_for(user):
    return Q(status=RequestStatus.DELIVERED) & (
        Q(transfer_to=user) | Q(uses__approved__isnull=True, uses__decided_by=user)
    )


def actions_for(req, user):
    actions = {}
    if req.status != RequestStatus.DELIVERED:
        return actions
    remaining, pending, available = custody_totals(req)
    reason = lambda label: forms.CharField(label=label, max_length=1000)
    if req.holder_id == user.pk:
        if req.transfer_to_id:
            actions["cancel_transfer"] = ("لغو انتقال", {})
        elif not req.received_confirmed_at:
            if not req.discrepancy:
                actions["dispute_delivery"] = ("اعلام مغایرت یا عدم دریافت", {"reason": reason("شرح مغایرت، کسری یا خرابی")})
        elif req.purpose in (RequestPurpose.CONSUMPTION, RequestPurpose.PROJECT) and available > 0:
            fields = ReturnForm(req=req).fields
            fields["quantity"].label = "مقدار مصرف یا نصب"
            if "units" in fields:
                fields["units"].label = "قطعه‌های مصرف یا نصب‌شده"
            fields["reason"] = reason("محل و شرح عملیات")
            actions["report_use"] = ("ثبت مصرف یا نصب برای تأیید مدیر", fields)
        elif req.purpose in (RequestPurpose.LOAN, RequestPurpose.EQUIPMENT) and not pending and remaining > 0:
            actions["transfer"] = ("پیشنهاد انتقال کل مانده", {"recipient": forms.ModelChoiceField(
                label="تحویل‌گیرنده جدید", queryset=User.objects.filter(
                    is_active=True, clearance__isnull=True, role__in=(Role.MIDDLE, Role.EMPLOYEE, Role.STOREKEEPER, Role.FINANCE, Role.CEO),
                ).exclude(pk=user.pk),
            )})
    if req.transfer_to_id == user.pk:
        actions["accept_transfer"] = ("تأیید دریافت و انتقال مسئولیت", {})
        actions["reject_transfer"] = ("رد انتقال", {})
    if req.discrepancy and user.can_post_inout and user.pk != req.holder_id:
        actions["resolve_delivery"] = ("ثبت نتیجه بررسی و ارسال برای تأیید مجدد", {"reason": reason("شرح رفع مغایرت")})
    row = req.uses.filter(approved=None, decided_by=user).first()
    if row and req.holder_id != user.pk and manager_for(req) == user:
        for key, label in (("approve_use", "تأیید مصرف یا نصب"), ("reject_use", "رد مصرف یا نصب")):
            actions[key] = (label, {"use_id": forms.IntegerField(initial=row.pk, widget=forms.HiddenInput)})
    return actions


def process_custody(req, actor, action, data):
    if action not in actions_for(req, actor):
        raise PermissionDenied
    reason = (data.get("reason") or "").strip()
    if action in ("report_use", "dispute_delivery", "resolve_delivery") and not reason:
        raise ValidationError("شرح عملیات الزامی است.")
    if action in ("dispute_delivery", "resolve_delivery"):
        req.discrepancy = reason if action == "dispute_delivery" else ""
        req.save(update_fields=["discrepancy"])
        event(req, actor, action, reason=reason)
        return
    if action == "report_use":
        manager = manager_for(req)
        if not manager or manager == actor:
            raise ValidationError("مدیر مستقل برای بررسی وجود ندارد.")
        form = ReturnForm(req=req, data={"quantity": data["quantity"], "units": [unit.pk for unit in data.get("units", [])]})
        if not form.is_valid():
            raise ValidationError(list(form.errors.as_data().values())[0])
        row = CustodyUse.objects.create(request=req, quantity=form.cleaned_data["quantity"], evidence=reason, decided_by=manager)
        row.units.set(form.cleaned_data.get("units", []))
        log = audit(actor, action, f"USE-{row.pk}", goods_request=req, visible=True,
                    details={"reason": reason, "quantity": str(row.quantity)})
        Notification.objects.create(recipient=manager, event=log)
        return
    if action in ("approve_use", "reject_use"):
        row = req.uses.select_for_update().filter(pk=data.get("use_id"), approved=None, decided_by=actor).first()
        if not row or (action == "approve_use" and custody_totals(req)[2] < 0):
            raise ValidationError("مانده یا درخواست تغییر کرده است.")
        row.approved = action == "approve_use"
        row.decided_at = timezone.now()
        row.save(update_fields=["approved", "decided_at"])
        event(req, actor, action, quantity=str(row.quantity), use_id=row.pk, signed=True)
        return
    if action == "transfer":
        target = User.objects.select_for_update().get(pk=data["recipient"].pk)
        if target == actor or not target.is_active or hasattr(target, "clearance"):
            raise ValidationError("گیرنده واجد شرایط نیست.")
        req.transfer_to = target
    else:
        target = req.holder
        if action == "accept_transfer":
            if hasattr(actor, "clearance"):
                raise ValidationError("در حال تسویه هستید.")
            req.custodian = actor
            req.received_confirmed_at = timezone.now()
            req.received_confirmed_by = actor
        req.transfer_to = None
    req.save(update_fields=["custodian", "transfer_to", "received_confirmed_at", "received_confirmed_by"])
    log = audit(actor, action, f"REQ-{req.case_id or req.pk}", goods_request=req, visible=True,
                details={"recipient": target.pk, "holder": req.holder_id, "quantity": str(custody_totals(req)[0])})
    if target != actor:
        Notification.objects.create(recipient=target, event=log)
