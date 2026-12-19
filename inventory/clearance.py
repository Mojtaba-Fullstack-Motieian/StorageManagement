from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods

from accounts.models import Role, User
from .models import Clearance, GoodsRequest, RequestStatus
from .return_views import custody_totals, held_by
from .workflow import audit


def blockers(employee):
    reasons = []
    requests = GoodsRequest.objects.filter(requester=employee)
    if requests.exclude(status__in=(RequestStatus.REJECTED, RequestStatus.DELIVERED)).exists():
        reasons.append("درخواست یا رزرو باز")
    if GoodsRequest.objects.filter(transfer_to=employee).exists():
        reasons.append("انتقال در انتظار پاسخ")
    held = GoodsRequest.objects.filter(held_by(employee), status=RequestStatus.DELIVERED).prefetch_related("returns", "uses")
    for req in held:
        remaining, pending, _ = custody_totals(req)
        if remaining or pending or req.discrepancy:
            reasons.append(f"مانده یا مغایرت تحویل REQ-{req.case_id or req.pk}، قلم {req.position}")
    if employee.advances.filter(request__settled_at=None).exists():
        reasons.append("تنخواه تسویه‌نشده")
    if requests.filter(purchase=True, status=RequestStatus.DELIVERED, settled_at=None).exists():
        reasons.append("خرید تسویه‌نشده")
    return reasons


def supervisor_for(employee):
    if employee.supervisor_id and employee.supervisor.is_active:
        return employee.supervisor
    return User.objects.filter(role=Role.CEO, is_active=True).first()


def deactivation_error(employee):
    reasons = blockers(employee)
    if reasons:
        return "ابتدا تعیین تکلیف کنید: " + "، ".join(reasons)
    process = Clearance.objects.filter(employee=employee).select_related("manager", "finance", "warehouse").first()
    if (not process or process.manager != supervisor_for(employee) or not process.finance or not process.warehouse
            or not process.finance.is_active or not process.warehouse.is_active
            or process.finance.role != Role.FINANCE or process.warehouse.role != Role.STOREKEEPER):
        return "تأیید تسویه مدیر، انبار و مالی لازم است."
    return ""


@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def clearances(request):
    actor = request.user
    if actor.role not in (Role.CEO, Role.MIDDLE, Role.STOREKEEPER, Role.FINANCE):
        raise PermissionDenied
    staff = User.objects.filter(is_active=True, role__in=(Role.MIDDLE, Role.EMPLOYEE, Role.STOREKEEPER, Role.FINANCE)).exclude(pk=actor.pk)
    if actor.role == Role.MIDDLE:
        staff = staff.filter(supervisor=actor)
    elif actor.role in (Role.FINANCE, Role.STOREKEEPER):
        staff = staff.filter(clearance__isnull=False)
    if request.method == "POST":
        employee = get_object_or_404(staff.select_for_update(of=("self",)), pk=request.POST.get("employee"))
        action = request.POST.get("action")
        row = Clearance.objects.filter(employee=employee).first()
        manager = supervisor_for(employee)
        if action == "cancel" and row and actor == manager:
            row.delete()
        elif action == "start" and actor == manager and not row:
            reasons = blockers(employee)
            if reasons:
                messages.error(request, "، ".join(reasons))
                return redirect("inventory:clearances")
            Clearance.objects.create(employee=employee, manager=actor)
        elif action == "approve" and row and actor.role in (Role.STOREKEEPER, Role.FINANCE):
            reasons = blockers(employee)
            if reasons or row.manager != manager:
                messages.error(request, "، ".join(reasons) or "مدیر تغییر کرده؛ تسویه را از نو شروع کنید.")
                return redirect("inventory:clearances")
            field = "finance" if actor.role == Role.FINANCE else "warehouse"
            setattr(row, field, actor)
            row.save(update_fields=[field])
        else:
            raise PermissionDenied
        audit(actor, "clearance_" + action, f"USER-{employee.pk}", details={"role": actor.role})
        messages.success(request, "تسویه به‌روزرسانی شد.")
        return redirect("inventory:clearances")
    rows = staff.select_related("supervisor", "clearance__manager", "clearance__warehouse", "clearance__finance").order_by("username")
    for person in rows:
        person.can_start = actor == supervisor_for(person)
        person.reasons = blockers(person)
    return render(request, "inventory/clearances.html", {"rows": rows})
