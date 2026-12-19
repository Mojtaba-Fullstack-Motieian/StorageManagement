from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Max
from django.utils import timezone

from accounts.models import Role, User
from .models import (
    ApprovalPolicy,
    AuditEvent,
    Document,
    DocumentLine,
    DocumentLineUnit,
    DocumentType,
    GoodsRequest,
    RequestCase,
    Item,
    ItemClass,
    Notification,
    RequestStatus as State,
    unit_allows_decimal,
)


def audit(actor, kind, record, **details):
    return AuditEvent.objects.create(actor=actor, kind=kind, record=record, **details)


def event(req, actor, kind, visible=True, signed=False, **details):
    if signed and not actor.signature_png:
        raise ValidationError("ابتدا تصویر امضای خود را ثبت کنید")
    row = audit(actor, kind, f"REQ-{req.case_id or req.pk}", goods_request=req, visible=visible,
                signature_png=actor.signature_png if signed else None,
                signed_name=actor.display_name if signed else "", details={"line": req.position, **details})
    if visible:
        state = details.get("after")
        recipients = {req.requester_id, req.holder_id}
        if kind == "accept_item" and req.ceo_id:
            recipients.add(req.ceo_id)
        if kind in ("approve_item", "reject_item", "dispute_delivery"):
            recipients.update(active_users(Role.STOREKEEPER).values_list("pk", flat=True))
        if state in (State.SPEC_REVIEW, State.SPLIT_REVIEW):
            recipients.add(req.requester_id)
        elif state in (State.SPEC_DRAFT, State.SPEC_REJECTED, State.SPEC_CONFIRMED,
                       State.SPLIT_REJECTED, State.SPLIT_CONFIRMED):
            recipients.update(active_users(Role.STOREKEEPER).values_list("pk", flat=True))
        elif state in (State.MIDDLE, State.PURCHASE_MIDDLE):
            recipients.add(req.middle_id)
        elif state == State.CEO:
            recipients.add(req.ceo_id)
        elif state in (State.FINANCE_PRICING, State.FINANCE_FUNDED, State.ARRIVED_WAREHOUSE):
            recipients.update(active_users(Role.STOREKEEPER).values_list("pk", flat=True))
        elif state in (State.FINANCE_CHAT, State.FINANCE_WAIT):
            recipients.update(active_users(Role.FINANCE).values_list("pk", flat=True))
            recipients.update(active_users(Role.STOREKEEPER).values_list("pk", flat=True))
        elif state in (State.NEW, State.ROUTE, State.READY, State.PURCHASED) or kind == "delivery_confirmed":
            recipients.update(active_users(Role.STOREKEEPER).values_list("pk", flat=True))
        Notification.objects.bulk_create([
            Notification(recipient_id=recipient, event=row)
            for recipient in recipients if recipient and (not actor or recipient != actor.pk)
        ])


def transition(req, actor, status, kind, **details):
    from .services import RESERVED_OPEN_STATES, reserve

    if (not req.purchase and status in RESERVED_OPEN_STATES) or (req.purchase and status == State.READY):
        if not req.reservation_active:
            reserve(req)
    else:
        req.reservation_expires_at = None
    old = req.status
    req.status = status
    req.save()
    event(req, actor, kind, before=old, after=status, revision=req.revision, **details)


def active_users(role):
    return User.objects.filter(role=role, is_active=True)


def find_middle(req, chosen=None):
    """انتخاب مدیر میانی واجد شرایط: ابتدا انتخاب انباردار، سپس سرپرست متقاضی."""
    if chosen is not None:
        if active_users(Role.MIDDLE).filter(pk=chosen.pk).exclude(pk=req.requester_id).exists():
            return chosen
        raise ValidationError("مدیر میانی واجد شرایط نیست.")
    return (
        req.middle
        if req.middle_id and active_users(Role.MIDDLE).filter(pk=req.middle_id).exists()
        else active_users(Role.MIDDLE).filter(pk=req.requester.supervisor_id).exclude(pk=req.requester_id).first()
    )


def send_spec(req, actor, spec_text, kind="spec_sent", reason=""):
    """ارسال مشخصات کالا از انبار به متقاضی برای تأیید."""
    text = (spec_text or "").strip()
    if not text:
        raise ValidationError("مشخصات کالا برای ارسال به متقاضی الزامی است.")
    req.spec_text = text
    req.spec_round += 1
    req.revision += 1
    transition(req, actor, State.SPEC_REVIEW, kind, spec=text, round=req.spec_round, reason=reason,
               signed=bool(req.case_id))


def purchase_item_summary(item, quantity):
    summary = f"{item} — {quantity} {item.get_unit_display()}"
    return f"{summary}\n{item.specifications}" if item.specifications else summary


def route(req, actor, *, policy=None, middle=None, kind="routed", reason="", signed=False):
    req.revision += 1
    item = req.item
    req.policy = policy or ""
    req.policy_version = item.policy_version if item else 0
    req.middle = find_middle(req, middle) if middle else find_middle(req)
    ceos = list(active_users(Role.CEO).exclude(pk=req.requester_id).order_by("id")[:1])
    req.ceo = ceos[0] if ceos else None
    if not req.policy:
        status = State.ROUTE
    elif req.policy == ApprovalPolicy.NONE:
        status = State.READY
    elif req.policy == ApprovalPolicy.CEO:
        status = State.CEO if req.ceo_id else State.ROUTE
    elif req.policy == ApprovalPolicy.MIDDLE:
        if req.middle_id:
            status = State.MIDDLE
        elif not req.requester.supervisor_id and req.ceo_id:
            status = State.CEO
        else:
            status = State.ROUTE
    elif req.policy == ApprovalPolicy.BOTH:
        if req.middle_id and req.ceo_id:
            status = State.MIDDLE
        elif not req.middle_id and req.ceo_id:
            status = State.CEO
        else:
            status = State.ROUTE
    else:
        status = State.ROUTE
    transition(req, actor, status, kind, reason=reason, policy=req.policy, signed=signed)
    event(req, actor, "request_revision", visible=False, policy=req.policy,
          item=req.item_id, quantity=str(req.quantity), purchase=req.purchase,
          middle=req.middle_id, ceo=req.ceo_id, revision=req.revision, reason=reason)


def can_finance_chat(req, user):
    return req.purchase and user.role in (Role.STOREKEEPER, Role.FINANCE) and req.status in (
        State.FINANCE_CHAT, State.FINANCE_WAIT, State.FINANCE_FUNDED,
        State.PURCHASED, State.ARRIVED_WAREHOUSE, State.READY, State.DELIVERED,
    )


def can_propose_supply(req):
    if (req.funded_amount is not None or req.actual_price_toman is not None or
            req.purchase_receipt_document_id or req.purchase_receipt_image or req.settled_at):
        return False
    if req.status in (State.NEW, State.SPEC_REJECTED, State.SPLIT_REJECTED,
                      State.SPEC_REVIEW, State.SPLIT_REVIEW, State.SPEC_CONFIRMED, State.SPLIT_CONFIRMED):
        return True
    if req.purchase:
        return req.status in (State.ROUTE, State.PURCHASE_MIDDLE, State.MIDDLE, State.CEO,
                              State.FINANCE_PRICING, State.FINANCE_CHAT, State.FINANCE_WAIT) and not req.payments.exists()
    return req.status == State.ROUTE and not req.shortfall_quantity


def propose_supply(req, actor, data):
    from .services import available_stock_for

    if not data.get("item"):
        raise ValidationError("کالای پیشنهادی را انتخاب کنید.")
    item = Item.objects.select_for_update().get(pk=data["item"].pk)
    if not item.is_active:
        raise ValidationError("کالای انتخاب‌شده غیرفعال است.")
    quantity = data.get("quantity") if data.get("quantity") is not None else req.requested_quantity
    if quantity <= 0:
        raise ValidationError("مقدار پیشنهادی باید مثبت باشد.")
    if quantity % 1 and (item.is_serial_tracked or not unit_allows_decimal(code=item.unit)):
        raise ValidationError("مقدار برای این کالا باید عدد صحیح باشد.")
    free = available_stock_for(item, exclude_request_id=req.pk)
    available = min(quantity, free)
    shortfall = quantity - available
    if available and not item.approval_policy:
        raise ValidationError("برای این کالا مجوز لازم برای خروج تعیین نشده است.")
    if data.get("preview_stock") is not None and data["preview_stock"] != available:
        raise ValidationError("سهم انبار تغییر کرد. پیشنهاد به‌روز را بررسی و دوباره ارسال کنید.")

    req.item = item
    req.quantity = available or quantity
    req.available_quantity = available
    req.shortfall_quantity = shortfall
    req.purchase = not available
    req.reservation_expires_at = req.confirmed_quantity = None
    req.policy = ApprovalPolicy.BOTH if req.purchase else item.approval_policy
    req.policy_version = item.policy_version
    req.middle = find_middle(req, data.get("middle"))
    req.ceo = None
    reason = data.get("reason", "")
    summary = purchase_item_summary(item, quantity)
    if available and shortfall:
        req.spec_text = summary
        req.spec_round += 1
        req.revision += 1
        transition(req, actor, State.SPLIT_REVIEW, "split_proposed", reason=reason,
                   available=str(available), shortfall=str(shortfall), spec=summary,
                   signed=bool(req.case_id))
    else:
        if item.item_class == ItemClass.SPECIALIZED and item.specifications:
            summary = item.specifications
        send_spec(req, actor, summary, kind="converted_to_purchase" if req.purchase else "matched", reason=reason)


def _create_purchase_leg(req, actor, quantity, reason=""):
    """ساخت قلم خرید برای مقدار ناموجود یک درخواست تفکیک‌شده."""
    case = RequestCase.objects.select_for_update().get(pk=req.case_id) if req.case_id else None
    position = 1
    if case:
        last = case.lines.aggregate(m=Max("position"))["m"] or 0
        position = last + 1
    middle = req.middle or find_middle(req)
    purchase = GoodsRequest.objects.create(
        case=case, position=position, requester=req.requester,
        item=req.item,
        description=req.description, purpose=req.purpose, requested_quantity=quantity, quantity=quantity,
        requested_unit=req.requested_unit, needed_from=req.needed_from, needed_to=req.needed_to,
        explanation=req.explanation, purchase=True, policy=ApprovalPolicy.BOTH,
        middle=middle, status=State.NEW, confirmed_quantity=quantity, spec_text=req.spec_text,
    )
    if middle:
        next_status = State.PURCHASE_MIDDLE
    elif not req.requester.supervisor_id:
        next_status = State.FINANCE_PRICING
    else:
        next_status = State.ROUTE
    transition(
        purchase, actor,
        next_status,
        "split_purchase_created", reason=reason,
        available=str(req.available_quantity), shortfall=str(quantity),
        source=req.pk, signed=bool(case),
    )
    return purchase


def materialize_split(req, actor, reason=""):
    """پس از تأیید متقاضی، قلم موجودی را مسیریابی و قلم خرید مابقی را ایجاد می‌کند."""
    from .services import available_stock_for

    item = Item.objects.select_for_update().get(pk=req.item_id)
    requested = req.available_quantity + req.shortfall_quantity
    free_stock = available_stock_for(item, exclude_request_id=req.pk)
    if not item.is_active or not item.approval_policy:
        raise ValidationError("کالا غیرفعال است یا مجوز خروج آن تعیین نشده است.")
    if free_stock < req.available_quantity:
        raise ValidationError("سهم موجودی تغییر کرده است؛ رزرو را تمدید یا درخواست را بازبینی کنید.")
    available = min(req.available_quantity, free_stock, requested)
    if available <= 0:
        raise ValidationError("موجودی آزاد برای تفکیک کافی نیست.")
    shortfall = requested - available
    req.available_quantity = available
    req.shortfall_quantity = shortfall
    req.quantity = available
    req.save()
    if shortfall > 0:
        _create_purchase_leg(req, actor, shortfall, reason)
    route(req, actor, policy=item.approval_policy, kind="sent_for_approval",
          reason=reason, signed=bool(req.case_id))


@transaction.atomic
def process(pk, actor, action, data):
    from .services import RESERVED_OPEN_STATES, next_document_number, post_document, reserve

    req = GoodsRequest.objects.select_for_update().get(pk=pk)
    people = {person.pk: person for person in User.objects.select_for_update().filter(
        pk__in=[req.requester_id, actor.pk]
    ).order_by("pk")}
    actor = people[actor.pk]
    req.requester = people[req.requester_id]
    if not actor.is_active:
        raise PermissionDenied
    status = req.status
    reason = data.get("reason", "")
    if actor.pk == req.requester_id and action in (
        "match", "purchase", "purchase_new_item", "send_spec", "send_approvals", "refer", "deliver", "refresh",
        "submit_finance_price", "finance_approve", "finance_funded", "finance_reject",
        "mark_purchased", "upload_purchase_receipt", "renew_reservation", "release_reservation",
    ):
        raise PermissionDenied
    if action == "cancel_request":
        if actor.pk != req.requester_id and not actor.can_post_inout:
            raise PermissionDenied
        if status in (State.REJECTED, State.DELIVERED, State.FINANCE_FUNDED, State.PURCHASED,
                      State.ARRIVED_WAREHOUSE) or req.purchase_receipt_document_id or req.payments.exists():
            raise ValidationError("این درخواست قابل لغو نیست.")
        if not reason.strip():
            raise ValidationError("دلیل لغو را وارد کنید.")
        transition(req, actor, State.REJECTED, "cancelled", reason=reason)
        return True
    if action in ("renew_reservation", "release_reservation"):
        if not actor.can_post_inout or not req.item_id or status not in RESERVED_OPEN_STATES or (
            req.purchase and status != State.READY
        ):
            raise PermissionDenied
        if action == "release_reservation":
            if not reason.strip():
                raise ValidationError("دلیل آزادسازی را وارد کنید.")
            req.reservation_expires_at = None
        else:
            reserve(req)
        req.save(update_fields=["reservation_expires_at"])
        event(req, actor, action, reason=reason, expires=str(req.reservation_expires_at or ""))
        return True
    if action in ("match", "purchase", "purchase_new_item", "deliver", "send_approvals") and (
        not req.requester.is_active or hasattr(req.requester, "clearance")
    ):
        raise ValidationError("متقاضی غیرفعال یا در حال تسویه است.")
    if action in ("confirm_spec", "reject_spec", "confirm_split", "reject_split") and (
        data.get("revision", req.revision) != req.revision
    ):
        raise ValidationError("پیشنهاد تغییر کرده است. صفحه را تازه کنید و پیشنهاد جدید را بررسی کنید.")
    if action in ("match", "purchase", "purchase_new_item"):
        if not actor.can_post_inout:
            raise PermissionDenied
        if not can_propose_supply(req):
            raise ValidationError("ویرایش پیشنهاد در این مرحله مجاز نیست.")
        req.pending_item_data = {}
        req.purchase_quantity = None
        req.estimated_price_toman = req.approved_amount = None
        req.vendor_name = req.payment_method = ""
        req.finance = None
        req.finance_due_date = req.finance_note = ""
        req.proposed_item = None
        req.proposed_item_confirmed = False
    if action == "purchase_new_item":
        item_data = data["item_data"]
        pending_item = Item(**item_data)
        pending_item.full_clean()
        quantity = data["purchase_quantity"]
        if quantity < req.requested_quantity:
            raise ValidationError("تعداد خرید نباید کمتر از مقدار درخواستی باشد.")
        if (pending_item.is_serial_tracked or not unit_allows_decimal(code=pending_item.unit)) and (
            quantity % 1 or req.requested_quantity % 1
        ):
            raise ValidationError("تعداد خرید و تحویل برای این واحد باید عدد صحیح باشد.")
        req.purchase = True
        req.item = None
        req.pending_item_data = item_data
        req.purchase_quantity = quantity
        req.quantity = req.requested_quantity
        req.policy = ApprovalPolicy.BOTH
        req.policy_version = 0
        req.reservation_expires_at = req.confirmed_quantity = None
        req.available_quantity = req.shortfall_quantity = Decimal("0")
        req.middle = find_middle(req)
        req.ceo = None
        req.estimated_price_toman = data["final_price"]
        req.vendor_name = data["vendor_name"]
        send_spec(req, actor, purchase_item_summary(pending_item, req.quantity), kind="new_item_purchase")
    elif action in ("match", "purchase"):
        if action == "purchase" and not reason.strip():
            raise ValidationError("دلیل تبدیل به خرید الزامی است.")
        propose_supply(req, actor, data)
    elif action == "send_spec":
        if not actor.can_post_inout:
            raise PermissionDenied
        if status not in (State.SPEC_DRAFT, State.SPEC_REJECTED) or not req.purchase or req.pending_item_data or req.item_id:
            raise ValidationError("ارسال مشخصات در این وضعیت مجاز نیست.")
        send_spec(req, actor, data.get("spec_text"), kind="spec_sent")
    elif action in ("confirm_spec", "reject_spec"):
        if actor.pk != req.requester_id:
            raise PermissionDenied
        if status != State.SPEC_REVIEW:
            raise ValidationError("این درخواست در انتظار تأیید مشخصات نیست.")
        if action == "confirm_spec":
            req.confirmed_quantity = req.quantity
            transition(req, actor, State.SPEC_CONFIRMED, "spec_confirmed",
                       round=req.spec_round, spec=req.spec_text, signed=bool(req.case_id))
        else:
            note = (data.get("requester_note") or "").strip()
            if not note:
                raise ValidationError("مشخصات مورد نظر خود را وارد کنید.")
            req.requester_note = note
            transition(req, actor, State.SPEC_REJECTED, "spec_rejected",
                       round=req.spec_round, note=note, signed=bool(req.case_id))
    elif action in ("confirm_split", "reject_split"):
        if actor.pk != req.requester_id:
            raise PermissionDenied
        if status != State.SPLIT_REVIEW:
            raise ValidationError("این درخواست در انتظار تأیید پیشنهاد تأمین جزئی نیست.")
        if action == "confirm_split":
            req.confirmed_quantity = req.available_quantity
            transition(req, actor, State.SPLIT_CONFIRMED, "split_confirmed",
                       available=str(req.available_quantity),
                       shortfall=str(req.shortfall_quantity), signed=bool(req.case_id))
        else:
            note = (data.get("requester_note") or "").strip()
            if not note:
                raise ValidationError("توضیح کالای مورد نظر خود را وارد کنید.")
            req.requester_note = note
            transition(req, actor, State.SPLIT_REJECTED, "split_rejected",
                       note=note, signed=bool(req.case_id))
    elif action == "send_approvals":
        if not actor.can_post_inout:
            raise PermissionDenied
        if status == State.SPLIT_CONFIRMED:
            if data.get("middle"):
                req.middle = find_middle(req, data["middle"])
            materialize_split(req, actor, reason)
        elif status == State.SPEC_CONFIRMED:
            if req.purchase:
                if req.pending_item_data:
                    route(req, actor, policy=ApprovalPolicy.BOTH, kind="finance_price_submitted",
                          signed=bool(req.case_id))
                    return True
                # برای درخواست خرید، پیش از ارسال به تأیید مدیرعامل باید قیمت، فروشنده و نحوه پرداخت ثبت شود.
                transition(req, actor, State.FINANCE_PRICING, "sent_for_pricing",
                           reason=reason, signed=bool(req.case_id))
                return True
            else:
                if not req.item_id:
                    raise ValidationError("کالای مرتبط مشخص نیست.")
                req.item = Item.objects.select_for_update().get(pk=req.item_id)
                policy = req.item.approval_policy
                if not policy:
                    raise ValidationError(
                        "برای این کالا مجوز لازم برای خروج تعیین نشده است؛ "
                        "ابتدا آن را در صفحه ویرایش کالا مشخص کنید."
                    )
                if not req.item.is_active:
                    raise ValidationError("کالای تأییدشده غیرفعال است.")
            middle = find_middle(req, data.get("middle")) if data.get("middle") else None
            route(req, actor, policy=policy, middle=middle, kind="sent_for_approval",
                  reason=reason, signed=bool(req.case_id))
        else:
            raise ValidationError("ابتدا باید متقاضی مشخصات را تأیید کند.")
    elif action in ("approve", "reject"):
        expected = {
            State.PURCHASE_MIDDLE: (Role.MIDDLE, req.middle_id),
            State.MIDDLE: (Role.MIDDLE, req.middle_id),
            State.CEO: (Role.CEO, req.ceo_id),
        }.get(status)
        if expected is None:
            raise ValidationError("این درخواست در وضعیت تأیید نیست.")
        if status == State.CEO:
            if actor.role != Role.CEO or actor.pk == req.requester_id:
                raise PermissionDenied
            req.ceo = actor
        elif expected != (actor.role, actor.pk) or actor.pk == req.requester_id:
            raise PermissionDenied
        if data.get("revision") != req.revision:
            raise ValidationError("درخواست تغییر کرده است؛ نسخه جدید را دوباره بررسی کنید.")
        if action == "reject" and not reason.strip():
            raise ValidationError("دلیل رد الزامی است.")
        if status == State.CEO and req.middle_id and not active_users(Role.MIDDLE).filter(pk=req.middle_id).exists():
            raise ValidationError("مدیر میانی غیرفعال است؛ درخواست باید دوباره ارجاع شود.")
        if action == "reject":
            next_status = State.REJECTED
        elif status == State.PURCHASE_MIDDLE:
            if req.item_id:
                # خریدِ ناشی از تفکیک تأمین: مشخصات کالا معلوم است؛ ابتدا برآورد قیمت/فروشنده و سپس تأیید مدیرعامل.
                next_status = State.FINANCE_PRICING
            else:
                # درخواست خرید عمومی: ابتدا انباردار مشخصات پیشنهادی را برای متقاضی می‌فرستد.
                next_status = State.SPEC_DRAFT
        elif status == State.MIDDLE:
            if req.purchase:
                if req.estimated_price_toman:
                    ceos = list(active_users(Role.CEO).exclude(pk=req.requester_id).order_by("id")[:1])
                    req.ceo = ceos[0] if ceos else None
                    next_status = State.CEO if req.ceo_id else State.ROUTE
                else:
                    next_status = State.FINANCE_PRICING
            else:
                next_status = State.CEO if req.policy == ApprovalPolicy.BOTH else State.READY
        else:
            if req.purchase:
                if req.estimated_price_toman:
                    req.approved_amount = req.estimated_price_toman
                    fin = active_users(Role.FINANCE).exclude(pk=req.requester_id).order_by("id").first()
                    if not fin:
                        raise ValidationError("مدیر مالی فعالی در سامانه تعریف نشده است.")
                    req.finance = fin
                    next_status = State.FINANCE_CHAT
                else:
                    next_status = State.FINANCE_PRICING
            else:
                next_status = State.READY
        transition(req, actor, next_status, action, reason=reason, stage=status, signed=bool(req.case_id and action == "approve"))
    elif action == "refer":
        if actor.role != Role.STOREKEEPER:
            raise PermissionDenied
        if status not in (State.ROUTE, State.MIDDLE, State.CEO) or not (req.item_id or req.purchase) or not reason.strip():
            raise ValidationError("درخواست قابل ارجاع نیست.")
        if not req.purchase and data.get("policy") not in (ApprovalPolicy.MIDDLE, ApprovalPolicy.BOTH):
            raise ValidationError("مسیر تأیید را انتخاب کنید.")
        middle = active_users(Role.MIDDLE).filter(pk=data["middle"].pk).exclude(pk=req.requester_id).first()
        if not middle:
            raise ValidationError("مدیر میانی واجد شرایط نیست.")
        if req.item_id:
            req.item = Item.objects.select_for_update().get(pk=req.item_id)
        route(req, actor, policy=ApprovalPolicy.BOTH if req.purchase else data["policy"], middle=middle, kind="referred", reason=reason)
    elif action in ("deliver", "refresh"):
        if not actor.can_post_inout:
            raise PermissionDenied
        is_arrived_purchase = bool(req.purchase and req.purchase_receipt_document_id)
        if status != State.READY or (req.purchase and not is_arrived_purchase) or not req.item_id:
            raise ValidationError("درخواست آماده تحویل نیست.")
        req.item = Item.objects.select_for_update().get(pk=req.item_id)
        if not req.item.is_active:
            raise ValidationError("کالای مرتبط غیرفعال است.")
        if not is_arrived_purchase:
            if req.item.consumable is None or req.item.project_related is None or not req.item.approval_policy:
                raise ValidationError("پیش از تحویل، مشخصات و مجوز خروج کالای مرتبط را در صفحه ویرایش کالا تکمیل کنید.")
            if req.item.policy_version != req.policy_version:
                route(req, actor, kind="policy_rechecked")
                return False
        if action == "refresh":
            return False
        if not req.reservation_active:
            from .services import PostingError
            raise PostingError("رزرو این درخواست فعال نیست؛ ابتدا آن را تمدید کنید.")
        units = list(data.get("units", []))
        if req.item.is_serial_tracked and len(units) != req.quantity:
            raise ValidationError("تعداد قطعه‌های انتخاب‌شده باید برابر مقدار مصوب باشد.")
        date = timezone.localdate()
        doc = Document.objects.create(
            doc_type=DocumentType.ISSUE, goods_request=req, date=date,
            number=next_document_number(DocumentType.ISSUE, date),
            submission_token=f"request:{req.pk}", created_by=actor,
            recipient_name=req.requester.display_name[:150],
            issue_reason=f"درخواست REQ-{req.case_id or req.pk}، قلم {req.position}",
        )
        line = DocumentLine.objects.create(document=doc, item=req.item, quantity=req.quantity)
        DocumentLineUnit.objects.bulk_create([
            DocumentLineUnit(line=line, unit=unit, position=index) for index, unit in enumerate(units)
        ])
        post_document(doc.pk, actor)
    elif action == "confirm_delivery":
        if actor.pk != req.holder_id:
            raise PermissionDenied
        if req.discrepancy:
            raise ValidationError("ابتدا مغایرت باید بررسی شود.")
        if status != State.DELIVERED:
            raise ValidationError("کالا هنوز تحویل داده نشده است.")
        if req.received_confirmed_at:
            return False
        req.received_confirmed_at = timezone.now()
        req.received_confirmed_by = actor
        req.save(update_fields=["received_confirmed_at", "received_confirmed_by"])
        event(req, actor, "delivery_confirmed", visible=True)
    elif action == "submit_finance_price":
        if not actor.can_post_inout:
            raise PermissionDenied
        if status not in (State.FINANCE_PRICING, State.SPEC_CONFIRMED) or not req.purchase or req.pending_item_data:
            raise ValidationError("ثبت برآورد قیمت در این وضعیت مجاز نیست.")
        price = data.get("estimated_price_toman")
        if price is None or price <= 0:
            raise ValidationError("قیمت برآوردی به تومان باید بزرگ‌تر از صفر باشد.")
        vendor_name = (data.get("vendor_name") or "").strip()
        if not vendor_name:
            raise ValidationError("نام فروشنده الزامی است.")
        req.estimated_price_toman = price
        req.vendor_name = vendor_name
        req.approved_amount = None
        if status == State.SPEC_CONFIRMED:
            middle = find_middle(req, data.get("middle")) if data.get("middle") else find_middle(req)
            route(
                req, actor, policy=ApprovalPolicy.BOTH, middle=middle,
                kind="finance_price_submitted", reason=reason, signed=bool(req.case_id),
            )
        else:
            req.revision += 1
            ceos = list(active_users(Role.CEO).exclude(pk=req.requester_id).order_by("id")[:1])
            req.ceo = ceos[0] if ceos else None
            next_status = State.CEO if req.ceo_id else State.ROUTE
            transition(
                req, actor, next_status, "finance_price_submitted",
                price=str(price), vendor=vendor_name,
                signed=bool(req.case_id),
            )
    elif action == "finance_chat_send":
        if not can_finance_chat(req, actor):
            raise PermissionDenied
        text = (data.get("message") or "").strip()
        if not text:
            raise ValidationError("متن پیام نمی‌تواند خالی باشد.")
        from .models import PurchaseChatMessage
        PurchaseChatMessage.objects.create(goods_request=req, sender=actor, message=text)
        if actor.role == Role.FINANCE and not req.finance_id:
            req.finance = actor
            req.save(update_fields=["finance"])
        event(req, actor, "finance_chat_message", visible=False, text=text[:120])
    elif status == State.DELIVERED and action not in ("record_payment", "settle_purchase", "verify_budget", "complete_invoice"):
        from .custody import process_custody
        process_custody(req, actor, action, data)
    else:
        from .purchasing import process_purchase
        process_purchase(req, actor, action, data)
    return True


@transaction.atomic
def receive_purchase_to_warehouse(pk, actor, *, item=None, quantity, serial_numbers=None):
    """ثبت ورود کالای خریداری‌شده به انبار از طریق سند ورود قطعی و انتقال درخواست به آماده تحویل."""
    from .services import next_document_number, post_document

    if not actor.can_post_inout:
        raise PermissionDenied
    req = GoodsRequest.objects.select_for_update().get(pk=pk)
    if req.requester_id == actor.pk or not User.objects.filter(pk=actor.pk, role=Role.STOREKEEPER, is_active=True).exists():
        raise PermissionDenied
    pending = bool(req.pending_item_data)
    if req.proposed_item_id or (not pending and (not req.item_id or not item or req.item_id != item.pk)):
        raise ValidationError("ابتدا تطبیق کالا باید به تأیید متقاضی و مدیرعامل برسد.")
    if not req.actual_price_toman or not req.purchase_receipt_image:
        raise ValidationError("فاکتور قطعی خرید لازم است.")
    if not req.purchase or req.status not in (State.PURCHASED, State.ARRIVED_WAREHOUSE):
        raise ValidationError("این درخواست در مرحله ثبت ورود کالای خریداری‌شده به انبار نیست.")
    if req.purchase_receipt_document_id:
        raise ValidationError("سند ورود برای این خرید قبلاً ثبت شده است.")
    if pending:
        if item is not None or req.item_id or quantity != req.purchase_quantity:
            raise ValidationError("رسید باید برای کالای جدید و دقیقاً به تعداد خرید مصوب ثبت شود.")
        item = Item(**req.pending_item_data, created_by=actor)
        item.full_clean()
    else:
        item = Item.objects.select_for_update().get(pk=item.pk)
    if not item.is_active:
        raise ValidationError("کالای انتخاب‌شده غیرفعال است.")
    if quantity is None or quantity <= 0:
        raise ValidationError("مقدار وارده باید بزرگ‌تر از صفر باشد.")
    if quantity < req.quantity:
        raise ValidationError(
            f"مقدار وارده ({quantity}) نمی‌تواند کمتر از مقدار درخواست ({req.quantity}) باشد."
        )
    if item.is_serial_tracked and quantity % 1:
        raise ValidationError("برای کالای سریال‌دار مقدار باید عدد صحیح باشد.")
    if not unit_allows_decimal(code=item.unit) and quantity != quantity.to_integral_value():
        raise ValidationError("مقدار برای واحد این کالا باید عدد صحیح باشد.")

    clean_serials = []
    if item.is_serial_tracked:
        raw = serial_numbers or []
        if isinstance(raw, str):
            raw = raw.splitlines()
        clean_serials = [line.strip() for line in raw if line.strip()]
        if len(clean_serials) != int(quantity):
            raise ValidationError(
                f"برای کالای سریال‌دار باید دقیقاً {int(quantity)} شماره سریال وارد کنید."
            )
        if len(set(clean_serials)) != len(clean_serials):
            raise ValidationError("شماره سریال‌های واردشده دارای مقدار تکراری است.")

    date = timezone.localdate()
    if pending:
        try:
            with transaction.atomic():
                item.save(force_insert=True)
        except IntegrityError as exc:
            if Item.objects.filter(internal_code=item.internal_code).exists():
                raise ValidationError("این کد فنی قبلاً ثبت شده است.") from exc
            raise
    doc = Document.objects.create(
        doc_type=DocumentType.RECEIPT,
        date=date,
        number=next_document_number(DocumentType.RECEIPT, date),
        submission_token=f"purchase-receive:{req.pk}",
        created_by=actor,
        note=f"ورود کالای خریداری‌شده برای درخواست REQ-{req.case_id or req.pk}، قلم {req.position}",
    )
    line = DocumentLine.objects.create(document=doc, item=item, quantity=quantity, total_cost=req.actual_price_toman)
    if clean_serials:
        DocumentLineUnit.objects.bulk_create([
            DocumentLineUnit(line=line, serial_number=sn, position=idx)
            for idx, sn in enumerate(clean_serials)
        ])
    post_document(doc.pk, actor)

    req.item = item
    req.pending_item_data = {}
    req.purchase_receipt_document = doc
    req.policy_version = item.policy_version
    transition(
        req, actor, State.READY, "marked_arrived",
        document=doc.number, item_id=item.pk, received_quantity=str(quantity),
    )
    return req, doc
