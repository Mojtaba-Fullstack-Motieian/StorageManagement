from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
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
        recipients = {req.requester_id}
        if state in (State.SPEC_REVIEW, State.SPLIT_REVIEW):
            recipients.add(req.requester_id)
        elif state in (State.SPEC_DRAFT, State.SPEC_REJECTED, State.SPEC_CONFIRMED,
                       State.SPLIT_REJECTED, State.SPLIT_CONFIRMED):
            recipients.update(active_users(Role.STOREKEEPER).values_list("pk", flat=True))
        elif state in (State.MIDDLE, State.PURCHASE_MIDDLE):
            recipients.add(req.middle_id)
        elif state == State.CEO:
            recipients.add(req.ceo_id)
        elif state in (State.NEW, State.ROUTE, State.READY, State.PURCHASED):
            recipients.update(active_users(Role.STOREKEEPER).values_list("pk", flat=True))
        Notification.objects.bulk_create([
            Notification(recipient_id=recipient, event=row)
            for recipient in recipients if recipient and (not actor or recipient != actor.pk)
        ])


def transition(req, actor, status, kind, **details):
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


def send_spec(req, actor, spec_text, kind="spec_sent"):
    """ارسال مشخصات کالا از انبار به متقاضی برای تأیید."""
    text = (spec_text or "").strip()
    if not text:
        raise ValidationError("مشخصات کالا برای ارسال به متقاضی الزامی است.")
    req.spec_text = text
    req.spec_round += 1
    req.revision += 1
    transition(req, actor, State.SPEC_REVIEW, kind, spec=text, round=req.spec_round,
               signed=bool(req.case_id))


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
    elif req.middle_id and (req.policy != ApprovalPolicy.BOTH or req.ceo_id):
        status = State.MIDDLE
    else:
        status = State.ROUTE
    transition(req, actor, status, kind, reason=reason, policy=req.policy, signed=signed)
    event(req, actor, "request_revision", visible=False, policy=req.policy,
          item=req.item_id, quantity=str(req.quantity), purchase=req.purchase,
          middle=req.middle_id, ceo=req.ceo_id, revision=req.revision, reason=reason)


def propose_split(req, actor, item, reason=""):
    """اگر موجودی کالا از مقدار درخواستی کمتر بود، پیشنهاد «تأمین جزئی + خرید مابقی» بساز.

    فقط زمانی فعال می‌شود که موجودی مثبت ولی کمتر از مقدار درخواستی باشد؛
    اگر موجودی صفر باشد مسیر عادی/خرید طی می‌شود.
    """
    requested = req.requested_quantity
    available = item.stock
    if available <= 0 or available >= requested:
        return False
    shortfall = requested - available
    req.item = item
    req.purchase = False
    req.available_quantity = available
    req.shortfall_quantity = shortfall
    req.quantity = available
    req.policy = item.approval_policy
    req.policy_version = item.policy_version
    req.save()
    transition(req, actor, State.SPLIT_REVIEW, "split_proposed",
               reason=reason, available=str(available), shortfall=str(shortfall),
               signed=bool(req.case_id))
    return True


def _create_purchase_leg(req, actor, quantity, reason=""):
    """ساخت قلم خرید برای مقدار ناموجود یک درخواست تفکیک‌شده."""
    case = req.case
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
        middle=middle, status=State.NEW,
    )
    transition(
        purchase, actor,
        State.PURCHASE_MIDDLE if middle else State.ROUTE,
        "split_purchase_created", reason=reason,
        available=str(req.available_quantity), shortfall=str(quantity),
        source=req.pk, signed=bool(case),
    )
    return purchase


def materialize_split(req, actor, reason=""):
    """پس از تأیید متقاضی، قلم موجودی را مسیریابی و قلم خرید مابقی را ایجاد می‌کند."""
    item = Item.objects.select_for_update().get(pk=req.item_id)
    requested = req.requested_quantity
    available = min(req.available_quantity, item.stock, requested)
    if available <= 0:
        # در این فاصله موجودی تمام شده است؛ کل درخواست به خرید تبدیل می‌شود.
        req.purchase = True
        req.item = None
        req.quantity = requested
        req.available_quantity = Decimal("0")
        req.shortfall_quantity = requested
        req.policy = ApprovalPolicy.BOTH
        req.middle = find_middle(req)
        req.ceo = None
        if not req.middle_id:
            raise ValidationError("برای درخواست خرید، مدیر میانی واجد شرایط لازم است.")
        transition(req, actor, State.PURCHASE_MIDDLE, "converted_to_purchase",
                   reason=reason, policy=req.policy, signed=bool(req.case_id))
        return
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
    from .services import next_document_number, post_document

    req = GoodsRequest.objects.select_for_update().get(pk=pk)
    actor = User.objects.select_for_update().get(pk=actor.pk)
    if not actor.is_active:
        raise PermissionDenied
    status = req.status
    reason = data.get("reason", "")
    if action in ("match", "purchase"):
        if not actor.can_post_inout:
            raise PermissionDenied
        if status not in (State.NEW, State.ROUTE, State.SPEC_REJECTED, State.SPLIT_REJECTED):
            raise ValidationError("این درخواست بسته شده است.")
        if action == "purchase" and not reason.strip():
            raise ValidationError("دلیل تبدیل به خرید الزامی است.")
        if action == "match" and not data.get("item"):
            raise ValidationError("کالای مرتبط را انتخاب کنید.")
        req.purchase = action == "purchase"
        if req.purchase:
            req.item = None
            req.quantity = req.requested_quantity
            if not unit_allows_decimal(name=req.requested_unit) and req.quantity != req.quantity.to_integral_value():
                raise ValidationError("مقدار برای واحد درخواستی باید عدد صحیح باشد.")
            req.policy = ApprovalPolicy.BOTH
            req.middle = find_middle(req, data.get("middle")) if data.get("middle") else find_middle(req)
            req.ceo = None
            if not req.middle_id:
                raise ValidationError("برای درخواست خرید، مدیر میانی واجد شرایط لازم است.")
            transition(req, actor, State.PURCHASE_MIDDLE, "converted_to_purchase",
                       reason=reason, policy=req.policy, signed=bool(req.case_id))
        else:
            item = Item.objects.select_for_update().get(pk=data["item"].pk)
            if not item.is_active:
                raise ValidationError("کالای انتخاب‌شده غیرفعال است.")
            req.item = item
            req.quantity = data.get("quantity") or req.requested_quantity
            req.available_quantity = Decimal("0")
            req.shortfall_quantity = Decimal("0")
            if item.is_serial_tracked and req.quantity % 1:
                raise ValidationError("مقدار قطعه باید عدد صحیح باشد.")
            if not unit_allows_decimal(code=item.unit) and req.quantity != req.quantity.to_integral_value():
                raise ValidationError("مقدار برای واحد این کالا باید عدد صحیح باشد.")
            if not item.approval_policy:
                raise ValidationError(
                    "برای این کالا مجوز لازم برای خروج تعیین نشده است؛ "
                    "ابتدا آن را در صفحه ویرایش کالا مشخص کنید."
                )
            # مسیر تأیید از مشخصات خود کالا خوانده می‌شود، نه انتخاب انباردار.
            req.policy = item.approval_policy
            req.policy_version = item.policy_version
            middle = find_middle(req, data.get("middle")) if data.get("middle") else None
            if middle:
                req.middle = middle
            if item.item_class == ItemClass.SPECIALIZED:
                # کالای تخصصی: مشخصات ثبت‌شده برای تأیید به متقاضی ارسال می‌شود.
                send_spec(req, actor, item.specifications, kind="matched")
            elif propose_split(req, actor, item, reason):
                # موجودی کمتر از مقدار درخواستی است؛ پیشنهاد تأمین جزئی به متقاضی رفت.
                pass
            else:
                route(req, actor, policy=req.policy, middle=middle, kind="matched",
                      reason=reason, signed=bool(req.case_id))
    elif action == "send_spec":
        if not actor.can_post_inout:
            raise PermissionDenied
        if status not in (State.SPEC_DRAFT, State.SPEC_REJECTED) or not req.purchase:
            raise ValidationError("ارسال مشخصات در این وضعیت مجاز نیست.")
        send_spec(req, actor, data.get("spec_text"), kind="spec_sent")
    elif action in ("confirm_spec", "reject_spec"):
        if actor.pk != req.requester_id:
            raise PermissionDenied
        if status != State.SPEC_REVIEW:
            raise ValidationError("این درخواست در انتظار تأیید مشخصات نیست.")
        if action == "confirm_spec":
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
            materialize_split(req, actor, reason)
        elif status == State.SPEC_CONFIRMED:
            if req.purchase:
                policy = ApprovalPolicy.BOTH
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
                if propose_split(req, actor, req.item, reason):
                    return True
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
        if status == State.CEO and not active_users(Role.MIDDLE).filter(pk=req.middle_id).exists():
            raise ValidationError("مدیر میانی غیرفعال است؛ درخواست باید دوباره ارجاع شود.")
        if action == "reject":
            next_status = State.REJECTED
        elif status == State.PURCHASE_MIDDLE:
            if req.item_id:
                # خریدِ ناشی از تفکیک تأمین: مشخصات کالا معلوم است و رفت‌وبرگشت مشخصات لازم نیست.
                if req.policy == ApprovalPolicy.BOTH:
                    ceos = list(active_users(Role.CEO).exclude(pk=req.requester_id).order_by("id")[:1])
                    req.ceo = ceos[0] if ceos else None
                    next_status = State.CEO if req.ceo_id else State.ROUTE
                else:
                    next_status = State.PURCHASED
            else:
                # درخواست خرید عمومی: ابتدا انباردار مشخصات پیشنهادی را برای متقاضی می‌فرستد.
                next_status = State.SPEC_DRAFT
        elif status == State.MIDDLE:
            next_status = State.CEO if (req.purchase or req.policy == ApprovalPolicy.BOTH) else State.READY
        else:
            next_status = State.PURCHASED if req.purchase else State.READY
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
        if status != State.READY or req.purchase or not req.item_id:
            raise ValidationError("درخواست آماده تحویل نیست.")
        req.item = Item.objects.select_for_update().get(pk=req.item_id)
        if not req.item.is_active or req.item.consumable is None or req.item.project_related is None or not req.item.approval_policy:
            raise ValidationError("پیش از تحویل، مشخصات و مجوز خروج کالای مرتبط را در صفحه ویرایش کالا تکمیل کنید.")
        if req.item.policy_version != req.policy_version:
            route(req, actor, kind="policy_rechecked")
            return False
        if action == "refresh":
            return False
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
    elif action == "upload_purchase_receipt":
        if not actor.can_post_inout:
            raise PermissionDenied
        if status != State.PURCHASED or not req.purchase:
            raise ValidationError("ثبت تصویر رسید خرید فقط برای درخواست خرید تأییدشده مجاز است.")
        image = data.get("purchase_receipt_image")
        if not image:
            raise ValidationError("انتخاب فایل تصویر رسید خرید الزامی است.")
        ext = (getattr(image, "name", "") or "").lower().rsplit(".", 1)[-1]
        if ext not in ("png", "jpg", "jpeg", "webp", "pdf"):
            raise ValidationError("فرمت فایل باید PNG، JPG، WEBP یا PDF باشد.")
        req.purchase_receipt_image = image
        req.save(update_fields=["purchase_receipt_image"])
        event(req, actor, "purchase_receipt_uploaded", file=req.purchase_receipt_image.name)
    else:
        raise PermissionDenied
    return True
