"""درخواست اصلاح موجودی توسط انباردار و تأیید/رد توسط مدیرعامل."""
from decimal import Decimal

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from accounts.models import Role
from .models import (
    AdjustmentRequestStatus,
    Document,
    DocumentLine,
    DocumentLineUnit,
    DocumentType,
    Item,
    ItemUnit,
    ItemUnitStatus,
    LineDirection,
    Notification,
    StockAdjustmentRequest,
    unit_allows_decimal,
)
from .services import PostingError, next_document_number, post_document
from .workflow import active_users, audit


class StockAdjustmentRequestForm(forms.Form):
    item = forms.ModelChoiceField(
        label="کالا",
        queryset=Item.objects.filter(is_active=True).order_by("name"),
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    direction = forms.ChoiceField(
        label="نوع تغییر موجودی",
        choices=LineDirection.choices,
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    quantity = forms.DecimalField(
        label="مقدار تغییر",
        min_value=Decimal("0.001"),
        max_digits=14,
        decimal_places=3,
        widget=forms.NumberInput(attrs={"class": "form-input", "dir": "ltr", "step": "any"}),
    )
    serial_numbers = forms.CharField(
        label="شماره سریال قطعه‌های جدید (فقط برای افزایش کالای سریال‌دار، هر سریال در یک خط)",
        required=False,
        widget=forms.Textarea(attrs={"class": "form-input", "rows": 3, "dir": "ltr"}),
    )
    units = forms.ModelMultipleChoiceField(
        label="انتخاب قطعه‌های کاهشی (فقط برای کاهش کالای سریال‌دار)",
        queryset=ItemUnit.objects.none(),
        required=False,
        widget=forms.CheckboxSelectMultiple,
    )
    reason = forms.CharField(
        label="علت درخواست اصلاح موجودی",
        widget=forms.Textarea(attrs={"class": "form-input", "rows": 3}),
    )

    def __init__(self, *args, selected_item=None, **kwargs):
        super().__init__(*args, **kwargs)
        item = selected_item
        if not item:
            raw_item = self.data.get("item") if self.is_bound else self.initial.get("item")
            if raw_item and str(raw_item).isdecimal():
                item = Item.objects.filter(pk=int(raw_item), is_active=True).first()
        if item and item.is_serial_tracked:
            self.fields["units"].queryset = ItemUnit.objects.filter(
                item=item, status=ItemUnitStatus.IN_STOCK
            ).order_by("internal_id")
        else:
            self.fields["units"].queryset = ItemUnit.objects.none()

    def clean(self):
        data = super().clean()
        item = data.get("item")
        direction = data.get("direction")
        quantity = data.get("quantity")
        reason = (data.get("reason") or "").strip()
        if not reason:
            self.add_error("reason", "ذکر علت اصلاح موجودی الزامی است.")
        if not item or quantity is None:
            return data
        if not unit_allows_decimal(code=item.unit) and quantity != quantity.to_integral_value():
            self.add_error("quantity", "مقدار برای واحد این کالا باید عدد صحیح باشد.")
        if item.is_serial_tracked:
            if quantity != quantity.to_integral_value():
                self.add_error("quantity", "برای کالای سریال‌دار مقدار باید عدد صحیح باشد.")
                return data
            if direction == LineDirection.IN:
                serials = [s.strip() for s in (data.get("serial_numbers") or "").splitlines() if s.strip()]
                if len(serials) != int(quantity):
                    self.add_error(
                        "serial_numbers",
                        f"برای افزایش کالای سریال‌دار باید دقیقاً {int(quantity)} شماره سریال وارد کنید.",
                    )
                elif len(set(serials)) != len(serials):
                    self.add_error("serial_numbers", "شماره سریال‌های واردشده دارای مقدار تکراری است.")
                elif ItemUnit.objects.filter(item=item, serial_number__in=serials).exists():
                    self.add_error("serial_numbers", "یکی از شماره سریال‌های واردشده قبلاً برای این کالا ثبت شده است.")
                data["clean_serials"] = serials
            else:
                units = list(data.get("units") or [])
                if len(units) != int(quantity):
                    self.add_error(
                        "units",
                        f"برای کاهش کالای سریال‌دار باید دقیقاً {int(quantity)} قطعه موجود را انتخاب کنید.",
                    )
        else:
            if direction == LineDirection.OUT and quantity > item.stock:
                self.add_error("quantity", f"مقدار کاهش بیشتر از موجودی فعلی کالا ({item.stock}) است.")
        data["reason"] = reason
        return data


@login_required
def adjustment_list(request):
    user = request.user
    if user.role not in (Role.STOREKEEPER, Role.CEO):
        raise PermissionDenied
    status_filter = (request.GET.get("status") or "all").strip()
    qs = StockAdjustmentRequest.objects.select_related(
        "item", "requested_by", "reviewed_by", "document"
    )
    if status_filter in AdjustmentRequestStatus.values:
        qs = qs.filter(status=status_filter)
    return render(request, "inventory/adjustment_list.html", {
        "rows": list(qs),
        "status_filter": status_filter,
        "pending_count": StockAdjustmentRequest.objects.filter(status=AdjustmentRequestStatus.PENDING).count(),
    })


@login_required
@require_http_methods(["GET", "POST"])
def adjustment_create(request):
    user = request.user
    if not user.can_post_inout:
        raise PermissionDenied
    selected_item = None
    raw_item = request.POST.get("item") or request.GET.get("item")
    if raw_item and str(raw_item).isdecimal():
        selected_item = Item.objects.filter(pk=int(raw_item), is_active=True).first()
    initial = {"item": selected_item.pk} if selected_item else {}
    form = StockAdjustmentRequestForm(request.POST or None, initial=initial, selected_item=selected_item)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            adj = StockAdjustmentRequest.objects.create(
                item=form.cleaned_data["item"],
                direction=form.cleaned_data["direction"],
                quantity=form.cleaned_data["quantity"],
                serial_numbers="\n".join(form.cleaned_data.get("clean_serials", [])),
                reason=form.cleaned_data["reason"],
                requested_by=user,
            )
            if form.cleaned_data["item"].is_serial_tracked and form.cleaned_data["direction"] == LineDirection.OUT:
                adj.units.set(form.cleaned_data["units"])
            ev = audit(
                user, "adjustment_requested", f"ADJ-REQ-{adj.pk}",
                visible=True,
                details={
                    "adjustment_request_id": adj.pk,
                    "item": adj.item.name,
                    "direction": adj.direction,
                    "quantity": str(adj.quantity),
                    "reason": adj.reason,
                },
            )
            Notification.objects.bulk_create([
                Notification(recipient_id=ceo_id, event=ev)
                for ceo_id in active_users(Role.CEO).values_list("pk", flat=True)
            ])
        messages.success(request, "درخواست اصلاح موجودی ثبت شد و برای تأیید مدیرعامل ارسال گردید.")
        return redirect("inventory:adjustment_detail", pk=adj.pk)

    serial_item_ids = list(
        Item.objects.filter(is_active=True, tracking_mode="serial").values_list("pk", flat=True)
    )
    return render(request, "inventory/adjustment_form.html", {
        "form": form,
        "selected_item": selected_item,
        "serial_item_ids": serial_item_ids,
    })


@login_required
@require_http_methods(["GET", "POST"])
def adjustment_detail(request, pk):
    user = request.user
    if user.role not in (Role.STOREKEEPER, Role.CEO):
        raise PermissionDenied
    adj = get_object_or_404(
        StockAdjustmentRequest.objects.select_related("item", "requested_by", "reviewed_by", "document")
        .prefetch_related("units"),
        pk=pk,
    )
    if request.method == "POST":
        if user.role != Role.CEO:
            raise PermissionDenied
        decision = (request.POST.get("decision") or "").strip()
        note = (request.POST.get("review_note") or "").strip()
        try:
            with transaction.atomic():
                adj = StockAdjustmentRequest.objects.select_for_update().select_related("item").get(pk=pk)
                if adj.status != AdjustmentRequestStatus.PENDING:
                    raise ValidationError("این درخواست قبلاً بررسی شده است.")
                if decision == "approve":
                    if not user.signature_png:
                        raise ValidationError("ابتدا تصویر امضای خود را ثبت کنید.")
                    date = timezone.localdate()
                    doc = Document.objects.create(
                        doc_type=DocumentType.ADJUSTMENT,
                        date=date,
                        number=next_document_number(DocumentType.ADJUSTMENT, date),
                        submission_token=f"adj-req:{adj.pk}",
                        created_by=adj.requested_by,
                        adjustment_reason=adj.reason[:200],
                        note=f"درخواست اصلاح #{adj.pk} — تأیید مدیرعامل: {note}" if note else f"درخواست اصلاح #{adj.pk}",
                    )
                    line = DocumentLine.objects.create(
                        document=doc,
                        item=adj.item,
                        quantity=adj.quantity,
                        direction=adj.direction,
                    )
                    if adj.item.is_serial_tracked:
                        if adj.direction == LineDirection.IN:
                            serials = [s.strip() for s in adj.serial_numbers.splitlines() if s.strip()]
                            DocumentLineUnit.objects.bulk_create([
                                DocumentLineUnit(line=line, serial_number=sn, position=idx)
                                for idx, sn in enumerate(serials)
                            ])
                        else:
                            units = list(adj.units.order_by("internal_id"))
                            DocumentLineUnit.objects.bulk_create([
                                DocumentLineUnit(line=line, unit=unit, position=idx)
                                for idx, unit in enumerate(units)
                            ])
                    post_document(doc.pk, user)
                    adj.status = AdjustmentRequestStatus.APPROVED
                    adj.reviewed_by = user
                    adj.reviewed_at = timezone.now()
                    adj.review_note = note
                    adj.document = doc
                    adj.save(update_fields=["status", "reviewed_by", "reviewed_at", "review_note", "document"])
                    ev = audit(
                        user, "adjustment_approved", f"ADJ-REQ-{adj.pk}",
                        visible=True,
                        signature_png=user.signature_png,
                        signed_name=user.display_name,
                        details={"adjustment_request_id": adj.pk, "document": doc.number, "note": note},
                    )
                    Notification.objects.create(recipient_id=adj.requested_by_id, event=ev)
                    messages.success(request, f"درخواست اصلاح تأیید و سند {doc.number} قطعی شد.")
                elif decision == "reject":
                    if not note:
                        raise ValidationError("ذکر علت رد درخواست الزامی است.")
                    adj.status = AdjustmentRequestStatus.REJECTED
                    adj.reviewed_by = user
                    adj.reviewed_at = timezone.now()
                    adj.review_note = note
                    adj.save(update_fields=["status", "reviewed_by", "reviewed_at", "review_note"])
                    ev = audit(
                        user, "adjustment_rejected", f"ADJ-REQ-{adj.pk}",
                        visible=True,
                        details={"adjustment_request_id": adj.pk, "reason": note},
                    )
                    Notification.objects.create(recipient_id=adj.requested_by_id, event=ev)
                    messages.info(request, "درخواست اصلاح موجودی رد شد.")
                else:
                    raise ValidationError("عملیات نامعتبر است.")
        except ValidationError as exc:
            messages.error(request, exc.message)
        except PostingError as exc:
            for msg in exc.all_messages():
                messages.error(request, msg)
        return redirect("inventory:adjustment_detail", pk=pk)

    return render(request, "inventory/adjustment_detail.html", {"adj": adj})
