from django import forms
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from accounts.models import Role, User
from .forms import JalaliDateField
from .jalali import format_jalali, parse_jalali
from .models import Item, PurchasePayment, RequestStatus as State
from .workflow import event, transition


PAYABLE = (State.FINANCE_FUNDED, State.PURCHASED, State.ARRIVED_WAREHOUSE, State.READY, State.DELIVERED)
RECEIVABLE = (State.PURCHASED, State.ARRIVED_WAREHOUSE)
PAYMENT_METHODS = ("تنخواه انباردار", "واریز مستقیم مالی به فروشنده", "چک / اعتباری", "کارت به کارت", "سایر")


def money(label, initial=None):
    return forms.DecimalField(label=label + " (تومان)", min_value=1, max_digits=16, decimal_places=0, initial=initial)


def actions_for(req, user):
    actions = {}
    if not req.purchase:
        return actions
    independent = user.pk != req.requester_id
    if user.can_post_inout and independent:
        if req.status == State.FINANCE_FUNDED:
            if not req.paid_amount:
                actions["reprice"] = ("درخواست بازنگری بودجه و تصویب مجدد", {
                    "amount": money("برآورد جدید"), "reason": forms.CharField(label="دلیل", max_length=500),
                })
            actions["mark_purchased"] = ("ثبت قطعی فاکتور خرید", {
                "actual_price_toman": money("مبلغ کل فاکتور", req.estimated_price_toman if req.pending_item_data else req.funded_amount),
                "purchase_receipt_image": forms.FileField(label="فاکتور خرید (تصویر یا PDF)"),
            })
        if req.status in RECEIVABLE and not req.proposed_item_id and not req.pending_item_data:
            actions["propose_item"] = ("پیشنهاد تطبیق یا جایگزینی کالا", {
                "item": forms.ModelChoiceField(label="کالای پیشنهادی", queryset=Item.objects.filter(is_active=True)),
                "reason": forms.CharField(label="شرح تطبیق یا علت تغییر", max_length=500),
            })
    if req.status in RECEIVABLE and req.proposed_item_id:
        if user.pk == req.requester_id and not req.proposed_item_confirmed:
            actions["accept_item"] = ("تأیید کالای پیشنهادی", {})
        if user.role == Role.CEO and independent and req.proposed_item_confirmed:
            actions["approve_item"] = ("تصویب تطبیق کالا برای ورود", {})
        if "accept_item" in actions or "approve_item" in actions:
            actions["reject_item"] = ("رد تطبیق کالا", {"reason": forms.CharField(label="علت رد", max_length=500)})
        for _, fields in actions.values():
            fields["proposal_id"] = forms.IntegerField(initial=req.proposed_item_id, widget=forms.HiddenInput)
    if user.role != Role.FINANCE or not independent:
        return actions
    if not req.funded_amount and req.status in PAYABLE and req.approved_amount and not req.settled_at:
        actions["verify_budget"] = ("تطبیق بودجه قبلی با مصوبه", {"amount": money("بودجه مستند")})
    if req.status in PAYABLE and req.status != State.FINANCE_FUNDED and not req.settled_at and (
        not req.purchase_receipt_image or not req.actual_price_toman
    ):
        fields = {}
        if not req.actual_price_toman:
            fields["actual_price_toman"] = money("مبلغ فاکتور قبلی")
        if not req.purchase_receipt_image:
            fields["purchase_receipt_image"] = forms.FileField(label="اصل فاکتور قبلی")
        actions["complete_invoice"] = ("تکمیل مستندات خرید قدیمی", fields)
    if req.status == State.FINANCE_CHAT:
        actions["finance_approve"] = ("تأیید برنامه تأمین مالی", {
            "payment_method": forms.ChoiceField(
                label="روش پرداخت توافق‌شده با انباردار", initial=req.payment_method,
                choices=[("", "روش پرداخت را انتخاب کنید")] + [(method, method) for method in PAYMENT_METHODS],
            ),
            "finance_due_date": JalaliDateField(label="تاریخ تأمین مالی"),
            "finance_note": forms.CharField(label="توضیحات", required=False),
        })
    if req.status in (State.FINANCE_CHAT, State.FINANCE_WAIT):
        actions["finance_reject"] = ("رد تأمین مالی", {"reason": forms.CharField(label="علت", max_length=500)})
    if req.status == State.FINANCE_WAIT:
        actions["finance_funded"] = ("ثبت تخصیص بودجه", {"amount": money("مبلغ تخصیص", req.approved_amount)})
    if req.status in PAYABLE and not req.settled_at:
        fields = {
            "amount": money("مبلغ تراکنش"),
            "reference": forms.CharField(label="شماره پیگیری یکتا", max_length=100),
            "paid_on": JalaliDateField(label="تاریخ تراکنش"),
            "refund": forms.BooleanField(label="برگشت وجه به شرکت", required=False),
        }
        if req.payment_method == "تنخواه انباردار":
            fields["advance_holder"] = forms.ModelChoiceField(label="مسئول تنخواه", queryset=User.objects.filter(
                is_active=True, role=Role.STOREKEEPER, clearance__isnull=True,
            ))
        else:
            fields["recipient"] = forms.CharField(label="طرف حساب", max_length=200, initial=req.vendor_name)
        actions["record_payment"] = ("ثبت تراکنش مالی", fields)
        if req.actual_price_toman and req.purchase_receipt_image and req.outstanding == 0:
            actions["settle_purchase"] = ("تسویه نهایی خرید و تنخواه", {})
    return actions


def checked_date(value):
    try:
        return parse_jalali(value)
    except (ValueError, OverflowError) as exc:
        raise ValidationError("تاریخ شمسی معتبر وارد کنید.") from exc


def record_payment(req, actor, data):
    amount = data.get("amount")
    reference = (data.get("reference") or "").strip()
    paid_on = checked_date(data.get("paid_on"))
    refund = bool(data.get("refund"))
    if not reference or not amount or amount <= 0 or amount != int(amount) or paid_on > timezone.localdate():
        raise ValidationError("مبلغ صحیح و مثبت، تاریخ غیرآینده و شماره پیگیری الزامی است.")
    net = req.paid_amount + (-amount if refund else amount)
    ceiling = req.actual_price_toman or req.funded_amount
    if net < 0 or not req.funded_amount or (not refund and net > min(ceiling, req.funded_amount)):
        raise ValidationError("مبلغ از سقف قابل پرداخت یا قابل برگشت بیشتر است.")
    holder = None
    recipient = (data.get("recipient") or "").strip()
    if req.payment_method == "تنخواه انباردار":
        holder = User.objects.select_for_update().filter(
            pk=getattr(data.get("advance_holder"), "pk", None), role=Role.STOREKEEPER, is_active=True,
        ).first()
        if not holder or hasattr(holder, "clearance") or req.payments.exclude(advance_holder=holder).exists():
            raise ValidationError("مسئول فعال و ثابت تنخواه را انتخاب کنید.")
        recipient = holder.display_name
    if not recipient:
        raise ValidationError("طرف حساب الزامی است.")
    try:
        with transaction.atomic():
            payment = PurchasePayment.objects.create(request=req, amount=amount, reference=reference,
                paid_on=paid_on, refund=refund, recipient=recipient, actor=actor, advance_holder=holder)
    except IntegrityError as exc:
        raise ValidationError("شماره پیگیری قبلاً ثبت شده است.") from exc
    event(req, actor, "payment_refund" if refund else "payment_recorded", payment=payment.pk,
          amount=str(amount), signed=True)


def process_purchase(req, actor, action, data):
    if action not in actions_for(req, actor):
        raise PermissionDenied
    if action == "reprice":
        amount = data.get("amount")
        reason = (data.get("reason") or "").strip()
        if not amount or amount <= 0 or not reason or req.actual_price_toman:
            raise ValidationError("برآورد و دلیل معتبر لازم است.")
        previous = {"estimate": str(req.estimated_price_toman), "approved": str(req.approved_amount),
                    "funded": str(req.funded_amount), "date": req.finance_due_date}
        req.estimated_price_toman = amount
        req.approved_amount = req.funded_amount = None
        req.finance_due_date = req.finance_note = ""
        req.finance = None
        req.ceo = User.objects.filter(is_active=True, role=Role.CEO).exclude(pk=req.requester_id).first()
        if not req.ceo:
            raise ValidationError("مدیرعامل مستقل و فعال لازم است.")
        req.revision += 1
        transition(req, actor, State.CEO, "reprice", prior=previous, reason=reason, amount=str(amount), signed=True)
    elif action == "finance_approve":
        if not req.approved_amount:
            raise ValidationError("تصویب مبلغ توسط مدیرعامل لازم است.")
        req.finance_due_date = format_jalali(checked_date(data.get("finance_due_date")))
        method = data.get("payment_method", req.payment_method)
        if method not in PAYMENT_METHODS:
            raise ValidationError("روش پرداخت توافق‌شده با انباردار را انتخاب کنید.")
        req.payment_method = method
        req.finance_note = (data.get("finance_note") or "").strip()
        req.finance = actor
        transition(req, actor, State.FINANCE_WAIT, "finance_approved",
                   due_date=req.finance_due_date, payment_method=method, note=req.finance_note, signed=True)
    elif action == "finance_reject":
        reason = (data.get("reason") or "").strip()
        if not reason:
            raise ValidationError("دلیل رد را وارد کنید.")
        req.finance = actor
        transition(req, actor, State.REJECTED, "finance_rejected", reason=reason)
    elif action in ("finance_funded", "verify_budget"):
        amount = data.get("amount")
        if (not amount or amount <= 0 or amount != int(amount) or not req.approved_amount
                or amount > req.approved_amount or amount < (req.actual_price_toman or 0)):
            raise ValidationError("مبلغ تخصیص باید مثبت و در حد مصوبه باشد.")
        req.funded_amount = amount
        req.finance = actor
        if action == "verify_budget":
            req.save(update_fields=["funded_amount", "finance"])
            event(req, actor, action, amount=str(amount), signed=True)
        else:
            transition(req, actor, State.FINANCE_FUNDED, action, amount=str(amount), signed=True)
    elif action == "record_payment":
        record_payment(req, actor, data)
    elif action == "settle_purchase":
        req.settled_at = timezone.now()
        req.save(update_fields=["settled_at"])
        event(req, actor, "purchase_settled", signed=True, amount=str(req.paid_amount))
    elif action in ("mark_purchased", "complete_invoice"):
        amount = req.actual_price_toman or data.get("actual_price_toman")
        if not amount or amount <= 0 or amount != int(amount) or not req.funded_amount or not req.approved_amount or amount > min(req.funded_amount, req.approved_amount):
            raise ValidationError("مبلغ فاکتور باید مثبت و در سقف مصوبه و بودجه باشد.")
        invoice = req.purchase_receipt_image or data.get("purchase_receipt_image")
        if not invoice or invoice.name.lower().rsplit(".", 1)[-1] not in ("png", "jpg", "jpeg", "webp", "pdf"):
            raise ValidationError("تصویر یا PDF فاکتور را ثبت کنید.")
        req.actual_price_toman = amount
        req.purchase_receipt_image = invoice
        if action == "complete_invoice":
            req.save(update_fields=["actual_price_toman", "purchase_receipt_image"])
            event(req, actor, action, actual_price=str(amount), signed=True)
        else:
            transition(req, actor, State.PURCHASED, "marked_purchased", actual_price=str(amount))
    elif action == "propose_item":
        item = data.get("item")
        reason = (data.get("reason") or "").strip()
        if not item or not item.is_active or not reason or req.item_id == item.pk:
            raise ValidationError("کالای متفاوت و علت تطبیق لازم است.")
        req.proposed_item = item
        req.proposed_item_confirmed = False
        req.save(update_fields=["proposed_item", "proposed_item_confirmed"])
        event(req, actor, action, item=item.pk, reason=reason)
    else:
        if req.proposed_item_id != data.get("proposal_id"):
            raise ValidationError("پیشنهاد تغییر کرده است؛ صفحه را بازخوانی کنید.")
        proposed = req.proposed_item_id
        if action == "accept_item":
            req.proposed_item_confirmed = True
        else:
            if action == "approve_item":
                req.item = req.proposed_item
            req.proposed_item = None
            req.proposed_item_confirmed = False
        req.save(update_fields=["item", "proposed_item", "proposed_item_confirmed"])
        event(req, actor, action, item=proposed, reason=data.get("reason", ""), signed=True)
