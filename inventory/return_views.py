import uuid
from decimal import Decimal

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from accounts.models import Role
from .models import (Document, DocumentLine, DocumentLineUnit, DocumentStatus, DocumentType,
                     GoodsRequest, GoodsReturn, ItemUnit, ItemUnitStatus, Notification,
                     RequestPurpose, RequestStatus, unit_allows_decimal)
from .services import PostingError, next_document_number, post_document
from .workflow import active_users, audit


OPERATIONAL = (Role.EMPLOYEE, Role.MIDDLE, Role.CEO, Role.STOREKEEPER)


def delivered_requests():
    return GoodsRequest.objects.filter(
        status=RequestStatus.DELIVERED, document__status=DocumentStatus.POSTED,
        document__doc_type=DocumentType.ISSUE,
    ).select_related("item", "requester", "case__project", "document")


def available_units(req):
    return ItemUnit.objects.filter(
        issued_document=req.document, item=req.item, status=ItemUnitStatus.ISSUED,
    ).exclude(goods_returns__goods_request=req, goods_returns__approved_at__isnull=True).distinct()


class ReturnForm(forms.Form):
    quantity = forms.DecimalField(label="مقدار مرجوعی", min_value=Decimal("0.001"), max_digits=14, decimal_places=3)
    units = forms.ModelMultipleChoiceField(label="قطعه‌های مرجوعی", queryset=ItemUnit.objects.none(), required=False, widget=forms.CheckboxSelectMultiple)
    reason = forms.CharField(label="دلیل مرجوعی", required=False, widget=forms.Textarea(attrs={"rows": 4}))

    def __init__(self, *args, req, **kwargs):
        super().__init__(*args, **kwargs)
        self.req = req
        if req.item.is_serial_tracked:
            self.fields["units"].queryset = available_units(req)
            self.fields["units"].required = True
        else:
            del self.fields["units"]

    def clean(self):
        data = super().clean()
        quantity = data.get("quantity")
        reserved = self.req.returns.aggregate(total=Sum("quantity"))["total"] or Decimal("0")
        if quantity is not None:
            if quantity > self.req.quantity - reserved:
                self.add_error("quantity", "مقدار از موجودی قابل مرجوعی بیشتر است.")
            if not unit_allows_decimal(code=self.req.item.unit) and quantity != quantity.to_integral_value():
                self.add_error("quantity", "مقدار برای این واحد باید عدد صحیح باشد.")
            if self.req.item.is_serial_tracked and data.get("units") is not None and quantity != data["units"].count():
                self.add_error("units", "تعداد قطعه‌های انتخاب‌شده باید برابر مقدار مرجوعی باشد.")
        return data


@login_required
def holdings(request):
    if request.user.role not in OPERATIONAL:
        raise PermissionDenied
    warehouse = request.GET.get("scope") == "warehouse"
    if warehouse and not request.user.can_post_inout:
        raise PermissionDenied
    rows = delivered_requests().prefetch_related("returns")
    if not warehouse:
        rows = rows.filter(requester=request.user)
    groups = [("امانت", []), ("نصب در پروژه", []), ("نوع استفاده مشخص نشده", [])]
    for req in rows.order_by("-created_at", "-pk"):
        returns = list(req.returns.all())
        approved = sum((row.quantity for row in returns if row.approved_at), Decimal("0"))
        pending = sum((row.quantity for row in returns if not row.approved_at), Decimal("0"))
        if req.quantity - approved <= 0:
            continue
        row = {"req": req, "remaining": req.quantity - approved, "pending": pending,
               "available": req.quantity - approved - pending}
        index = 0 if req.purpose == RequestPurpose.LOAN else 1 if req.purpose == RequestPurpose.PROJECT else 2
        groups[index][1].append(row)
    return render(request, "inventory/holdings.html", {"groups": groups, "warehouse": warehouse})


@login_required
@require_http_methods(["GET", "POST"])
def return_create(request, pk):
    if request.user.role not in OPERATIONAL:
        raise PermissionDenied
    with transaction.atomic():
        req = get_object_or_404(delivered_requests().select_for_update(of=("self",)), pk=pk, requester=request.user)
        form = ReturnForm(request.POST or None, req=req)
        if request.method == "POST" and form.is_valid():
            row = GoodsReturn.objects.create(goods_request=req, quantity=form.cleaned_data["quantity"], reason=form.cleaned_data["reason"])
            if req.item.is_serial_tracked:
                row.units.set(form.cleaned_data["units"])
            event = audit(request.user, "return_requested", f"RET-{row.pk}", goods_request=req, visible=True,
                          details={"return_id": row.pk, "quantity": str(row.quantity)})
            Notification.objects.bulk_create([Notification(recipient=user, event=event)
                                              for user in active_users(Role.STOREKEEPER).exclude(pk=request.user.pk)])
            messages.success(request, "درخواست مرجوعی برای انبار ارسال شد.")
            return redirect("inventory:holdings")
    return render(request, "inventory/return_form.html", {"form": form, "req": req})


@login_required
def return_queue(request):
    if not request.user.can_post_inout:
        raise PermissionDenied
    rows = GoodsReturn.objects.filter(approved_at__isnull=True).select_related("goods_request__item", "goods_request__requester", "goods_request__case__project").prefetch_related("units").order_by("created_at")
    return render(request, "inventory/return_queue.html", {"rows": rows})


@login_required
@require_POST
def return_approve(request, pk):
    if not request.user.can_post_inout:
        raise PermissionDenied
    try:
        with transaction.atomic():
            request_id = get_object_or_404(GoodsReturn.objects.only("goods_request_id"), pk=pk).goods_request_id
            req = get_object_or_404(delivered_requests().select_for_update(of=("self",)), pk=request_id)
            row = GoodsReturn.objects.select_for_update().get(pk=pk)
            if row.approved_at:
                messages.info(request, "این مرجوعی قبلاً تأیید شده است.")
                return redirect("inventory:return_queue")
            approved = req.returns.filter(approved_at__isnull=False).aggregate(total=Sum("quantity"))["total"] or Decimal("0")
            if row.quantity > req.quantity - approved:
                raise PostingError("مقدار مرجوعی از مقدار باقی‌مانده بیشتر است.")
            today = timezone.localdate()
            document = Document.objects.create(
                doc_type=DocumentType.RECEIPT, date=today, number=next_document_number(DocumentType.RECEIPT, today),
                submission_token=uuid.uuid4().hex, created_by=request.user, related_document=req.document,
                note=f"مرجوعی RET-{row.pk} از {req.requester.display_name}: {row.reason}",
            )
            line = DocumentLine.objects.create(document=document, item=req.item, quantity=row.quantity)
            if req.item.is_serial_tracked:
                for position, unit in enumerate(row.units.all()):
                    DocumentLineUnit.objects.create(line=line, unit=unit, position=position)
            row.document = document
            row.save(update_fields=["document"])
            post_document(document.pk, request.user)
            row.approved_by = request.user
            row.approved_at = timezone.now()
            row.save(update_fields=["approved_by", "approved_at"])
            event = audit(request.user, "return_approved", f"RET-{row.pk}", goods_request=req, visible=True,
                          details={"return_id": row.pk, "quantity": str(row.quantity), "document": document.number})
            if req.requester_id != request.user.pk:
                Notification.objects.create(recipient=req.requester, event=event)
            messages.success(request, f"مرجوعی تأیید و سند {document.number} ثبت شد.")
    except PostingError as error:
        messages.error(request, error.message)
    return redirect("inventory:return_queue")
