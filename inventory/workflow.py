from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from accounts.models import Role, User
from .models import ApprovalPolicy, AuditEvent, Document, DocumentLine, DocumentLineUnit, DocumentType, GoodsRequest, Item, Notification, RequestStatus as State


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
        if state == State.MIDDLE:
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


def route(req, actor, *, policy=None, middle=None, kind="routed", reason="", signed=False):
    req.revision += 1
    item = req.item
    req.policy = policy or ""
    req.policy_version = item.policy_version if item else 0
    req.middle = middle or active_users(Role.MIDDLE).filter(pk=req.requester.supervisor_id).exclude(pk=req.requester_id).first()
    ceos = list(active_users(Role.CEO).exclude(pk=req.requester_id)[:2])
    req.ceo = ceos[0] if len(ceos) == 1 else None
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
        if status not in (State.NEW, State.ROUTE, State.MIDDLE, State.CEO, State.READY):
            raise ValidationError("این درخواست بسته شده است.")
        if action == "purchase" and not reason.strip():
            raise ValidationError("دلیل تبدیل به خرید الزامی است.")
        if action == "match" and data.get("policy") not in (ApprovalPolicy.MIDDLE, ApprovalPolicy.BOTH):
            raise ValidationError("مسیر تأیید را انتخاب کنید.")
        if action == "match" and not data.get("item"):
            raise ValidationError("کالای مرتبط را انتخاب کنید.")
        req.purchase = action == "purchase"
        req.item = Item.objects.select_for_update().get(pk=data["item"].pk) if not req.purchase and data.get("item") else None
        req.quantity = (data.get("quantity") or req.requested_quantity) if not req.purchase else req.requested_quantity
        if req.item and not req.purchase and req.item.is_serial_tracked and req.quantity % 1:
            raise ValidationError("مقدار قطعه باید عدد صحیح باشد.")
        middle = data.get("middle")
        if middle and not active_users(Role.MIDDLE).filter(pk=middle.pk).exclude(pk=req.requester_id).exists():
            raise ValidationError("مدیر میانی واجد شرایط نیست.")
        route(req, actor, policy=ApprovalPolicy.BOTH if req.purchase else data["policy"], middle=middle,
              kind="converted_to_purchase" if req.purchase else "matched", reason=reason, signed=bool(req.case_id))
    elif action in ("approve", "reject"):
        expected = {State.MIDDLE: (Role.MIDDLE, req.middle_id), State.CEO: (Role.CEO, req.ceo_id)}.get(status)
        if expected != (actor.role, actor.pk) or actor.pk == req.requester_id:
            raise PermissionDenied
        if data.get("revision") != req.revision:
            raise ValidationError("درخواست تغییر کرده است؛ نسخه جدید را دوباره بررسی کنید.")
        if action == "reject" and not reason.strip():
            raise ValidationError("دلیل رد الزامی است.")
        if status == State.CEO and not active_users(Role.MIDDLE).filter(pk=req.middle_id).exists():
            raise ValidationError("مدیر میانی غیرفعال است؛ درخواست باید دوباره ارجاع شود.")
        next_status = State.REJECTED if action == "reject" else (
            State.CEO if status == State.MIDDLE and (req.purchase or req.policy == ApprovalPolicy.BOTH) else
            State.PURCHASED if req.purchase else State.READY
        )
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
    else:
        raise PermissionDenied
    return True
