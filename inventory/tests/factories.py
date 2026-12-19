"""ساخت داده کمکی برای تست‌ها."""
import datetime as _dt
import uuid
from decimal import Decimal

from accounts.models import Role, User
from inventory import services
from inventory.models import (
    ApprovalPolicy,
    Category,
    GoodsRequest,
    RequestStatus,
    Document,
    DocumentLine,
    DocumentLineUnit,
    DocumentType,
    Item,
    ItemBalance,
    ItemClass,
    LineDirection,
    TrackingMode,
    UnitOfMeasure,
)


def make_user(username, role):
    user = User(username=username, role=role)
    user.set_password("Test@12345")
    user.save()
    return user


def make_manager(username="mgr"):
    return make_user(username, Role.CEO)


def make_storekeeper(username="keeper"):
    return make_user(username, Role.STOREKEEPER)


def make_viewer(username="viewer"):
    return make_user(username, Role.VIEWER)


def make_bulk_item(code="BULK-1", name="کالای تعدادی"):
    item = Item.objects.create(
        name=name,
        internal_code=code,
        unit=UnitOfMeasure.PIECE,
        tracking_mode=TrackingMode.BULK,
    )
    ItemBalance.objects.create(item=item)
    return item


def make_serial_item(code="SER-1", name="کالای تک‌قطعه‌ای"):
    item = Item.objects.create(
        name=name,
        internal_code=code,
        unit=UnitOfMeasure.PIECE,
        tracking_mode=TrackingMode.SERIAL,
    )
    ItemBalance.objects.create(item=item)
    return item


def make_category(name="دسته نمونه"):
    return Category.objects.create(name=name)


def make_specialized_item(code="SPEC-1", name="کالای تخصصی", specifications="مشخصات کامل کالای تخصصی"):
    item = make_bulk_item(code=code, name=name)
    item.item_class = ItemClass.SPECIALIZED
    item.manufacturer_model_code = f"MODEL-{code}"
    item.specifications = specifications
    item.save()
    return item


def new_document(doc_type, user, **extra):
    doc_date = extra.pop("date", _dt.date.today())
    document = Document(
        doc_type=doc_type,
        date=doc_date,
        submission_token=uuid.uuid4().hex,
        created_by=user,
        **extra,
    )
    document.number = services.next_document_number(doc_type, doc_date)
    document.save()
    return document


def add_bulk_line(document, item, quantity, direction=LineDirection.IN):
    if document.doc_type == DocumentType.ISSUE:
        link_approved_request(document, item, quantity)
    return DocumentLine.objects.create(
        document=document,
        item=item,
        quantity=Decimal(str(quantity)),
        direction=direction,
        position=document.lines.count(),
    )


def add_serial_in_line(document, item, serials):
    line = DocumentLine.objects.create(
        document=document, item=item, quantity=Decimal("0"), position=document.lines.count()
    )
    for index, serial in enumerate(serials):
        DocumentLineUnit.objects.create(line=line, position=index, serial_number=serial)
    return line


def add_serial_out_line(document, item, units):
    link_approved_request(document, item, len(units))
    line = DocumentLine.objects.create(
        document=document,
        item=item,
        quantity=Decimal("0"),
        direction=LineDirection.OUT,
        position=document.lines.count(),
    )
    for index, unit in enumerate(units):
        DocumentLineUnit.objects.create(line=line, position=index, unit=unit)
    return line


def link_approved_request(document, item, quantity):
    if document.goods_request_id:
        return
    item.approval_policy = ApprovalPolicy.NONE
    item.consumable = False
    item.project_related = False
    item.save()
    document.goods_request = GoodsRequest.objects.create(
        requester=User.objects.get_or_create(username="issue-recipient", defaults={"role": Role.EMPLOYEE})[0],
        description=item.name, item=item,
        requested_quantity=quantity, quantity=quantity, policy=item.approval_policy,
        policy_version=item.policy_version, status=RequestStatus.READY,
    )
    document.save(update_fields=["goods_request"])


def stock_up(item, quantity, user, doc_type=DocumentType.RECEIPT):
    """ثبت موجودی اولیه برای شروع تست."""
    document = new_document(doc_type, user)
    if item.is_serial_tracked:
        serials = [f"SN-{item.internal_code}-{index}" for index in range(int(quantity))]
        add_serial_in_line(document, item, serials)
    else:
        add_bulk_line(document, item, quantity)
    services.post_document(document.pk, user)
    item.refresh_from_db()
    return document
