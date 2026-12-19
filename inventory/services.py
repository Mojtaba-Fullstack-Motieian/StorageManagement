"""منطق دامنه انبار: شماره‌گذاری، اعتبارسنجی و ثبت قطعی تراکنشی."""
from __future__ import annotations

import datetime as _dt
from decimal import Decimal, InvalidOperation

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone

from accounts.models import Role, User
from .jalali import jalali_year
from .workflow import audit, transition
from .models import (
    DOCUMENT_NUMBER_PREFIX,
    Document,
    DocumentLine,
    DocumentSequence,
    DocumentStatus,
    DocumentType,
    Item,
    ItemBalance,
    ItemUnit,
    ItemUnitStatus,
    LineDirection,
    StockLedgerEntry,
    TrackingMode,
    GoodsRequest,
    RequestStatus,
    unit_allows_decimal,
)


class PostingError(Exception):
    """خطای قابل نمایش هنگام ثبت قطعی سند."""

    def __init__(self, message: str = "ثبت قطعی سند انجام نشد.", errors=None):
        super().__init__(message)
        self.message = message
        self.errors: dict[str, str] = errors or {}

    def all_messages(self) -> list[str]:
        messages = [self.message] if self.message else []
        messages.extend(self.errors.values())
        return messages


def user_can_post(document: Document, user) -> bool:
    """کنترل دسترسی ثبت قطعی، مستقل از رابط کاربری."""
    if not user.is_authenticated:
        return False
    if document.doc_type == DocumentType.ISSUE and not document.goods_request_id:
        return False
    if document.doc_type == DocumentType.ADJUSTMENT:
        return getattr(user, "role", None) == Role.CEO
    if document.doc_type == DocumentType.OPENING:
        return bool(user.can_post_admin_documents)
    return bool(user.can_post_inout)


# --------------------------------------------------------------------------
# رزرو موجودی در درخواست‌های باز
# --------------------------------------------------------------------------

RESERVED_OPEN_STATES = (
    RequestStatus.ROUTE,
    RequestStatus.SPEC_REVIEW,
    RequestStatus.SPEC_CONFIRMED,
    RequestStatus.SPLIT_REVIEW,
    RequestStatus.SPLIT_CONFIRMED,
    RequestStatus.MIDDLE,
    RequestStatus.CEO,
    RequestStatus.READY,
)


def reserved_queryset(item_id=None, exclude_request_id=None):
    """درخواست‌های بازی که مقدار مشخصی از موجودی انبار را رزرو کرده‌اند."""
    qs = GoodsRequest.objects.filter(
        Q(item__isnull=False, reservation_expires_at__gt=timezone.now())
        & (
            Q(purchase=False, status__in=RESERVED_OPEN_STATES)
            | Q(purchase=True, status=RequestStatus.READY, purchase_receipt_document__isnull=False)
        )
    )
    if item_id is not None:
        qs = qs.filter(item_id=item_id)
    if exclude_request_id is not None:
        qs = qs.exclude(pk=exclude_request_id)
    return qs


def reserved_quantities_map(item_ids=None, exclude_request_id=None) -> dict[int, Decimal]:
    """نقشهٔ item_id -> مجموع مقدار رزروشده."""
    qs = reserved_queryset(exclude_request_id=exclude_request_id)
    if item_ids is not None:
        qs = qs.filter(item_id__in=item_ids)
    rows = qs.values("item_id").annotate(total=Sum("quantity"))
    return {row["item_id"]: (row["total"] or Decimal("0")) for row in rows}


def reserved_quantity_for(item_id: int, exclude_request_id=None) -> Decimal:
    total = reserved_queryset(item_id=item_id, exclude_request_id=exclude_request_id).aggregate(
        total=Sum("quantity")
    )["total"]
    return total or Decimal("0")


def available_stock_for(item: Item, exclude_request_id=None) -> Decimal:
    """موجودی آزاد (کل موجودی منهای مقدار رزروشده در درخواست‌های باز دیگر)."""
    current = (
        ItemBalance.objects.filter(item_id=item.pk).values_list("quantity", flat=True).first()
        or Decimal("0")
    )
    reserved = reserved_quantity_for(item.pk, exclude_request_id=exclude_request_id)
    free = current - reserved
    return free if free > 0 else Decimal("0")


def active_reservations_for(item_id: int, exclude_request_id=None):
    return (
        reserved_queryset(item_id=item_id, exclude_request_id=exclude_request_id)
        .select_related("requester", "case")
        .order_by("created_at", "id")
    )


def assert_can_post(document: Document, user) -> None:
    if not user_can_post(document, user):
        raise PermissionDenied("ثبت قطعی این سند مجاز نیست.")


def reserve(req):
    from django.conf import settings
    from django.core.exceptions import ValidationError

    item = Item.objects.select_for_update().get(pk=req.item_id)
    if not item.is_active or available_stock_for(item, req.pk) < req.quantity:
        raise ValidationError("موجودی آزاد کافی نیست؛ تأمین از خرید یا آزادسازی رزرو را بررسی کنید.")
    req.reservation_expires_at = timezone.now() + _dt.timedelta(
        days=getattr(settings, "WAREHOUSE_RESERVATION_DAYS", 7)
    )


# --------------------------------------------------------------------------
# شماره‌گذاری
# --------------------------------------------------------------------------
def next_document_number(doc_type: str, doc_date: _dt.date) -> str:
    """تولید شماره داخلی سند به‌صورت اتمی.

    قفل ردیف شمارنده تضمین می‌کند دو درخواست هم‌زمان شماره تکراری نگیرند.
    """
    with transaction.atomic():
        DocumentSequence.objects.get_or_create(doc_type=doc_type)
        sequence = DocumentSequence.objects.select_for_update().get(doc_type=doc_type)
        sequence.last_number += 1
        sequence.save(update_fields=["last_number"])
        number = sequence.last_number
    prefix = DOCUMENT_NUMBER_PREFIX[doc_type]
    return f"{prefix}-{jalali_year(doc_date)}-{number:04d}"


def next_unit_internal_id(item: Item, reserved: set[str] | None = None) -> str:
    """ساخت شناسه داخلی یکتا برای یک قطعه جدید از همان کالا."""
    reserved = reserved if reserved is not None else set()
    existing = set(ItemUnit.objects.filter(item=item).values_list("internal_id", flat=True))
    candidate_index = len(existing) + 1
    while True:
        candidate = f"{item.internal_code}-{candidate_index:05d}"
        if (
            candidate not in reserved
            and candidate not in existing
            and not ItemUnit.objects.filter(internal_id=candidate).exists()
        ):
            reserved.add(candidate)
            return candidate
        candidate_index += 1


# --------------------------------------------------------------------------
# اعتبارسنجی
# --------------------------------------------------------------------------
def parse_decimal(value, field_label: str) -> Decimal:
    from .jalali import normalize_number

    try:
        result = Decimal(normalize_number(value) or "0")
    except (InvalidOperation, TypeError):
        raise PostingError(errors={field_label: "مقدار باید عدد باشد."})
    return result


def collect_draft_errors(document: Document) -> list[str]:
    """بررسی ساختاری سند پیش‌نویس، بدون قفل‌گذاری."""
    errors: list[str] = []
    lines = list(document.lines.select_related("item"))

    if not lines:
        errors.append("سند باید حداقل یک قلم داشته باشد.")

    seen_serials: dict[int, set[str]] = {}

    for index, line in enumerate(lines, start=1):
        if not line.item.is_active and not hasattr(document, "goods_return"):
            errors.append(f"ردیف {index}: کالای «{line.item.name}» غیرفعال است.")
        if line.item.is_serial_tracked:
            entries = list(line.unit_entries.all())
            if not entries:
                errors.append(
                    f"ردیف {index}: برای کالای رهگیری‌شده «{line.item.name}» باید قطعه انتخاب شود."
                )
            item_serials = seen_serials.setdefault(line.item_id, set())
            for entry in entries:
                serial = (entry.serial_number or "").strip()
                if not serial:
                    continue
                if serial in item_serials:
                    errors.append(
                        f"ردیف {index}: شماره سریال «{serial}» برای این کالا تکراری است."
                    )
                item_serials.add(serial)
            incoming = [
                (entry.serial_number or "").strip()
                for entry in entries
                if (entry.serial_number or "").strip()
            ]
            if incoming:
                already_registered = set(
                    ItemUnit.objects.filter(
                        item_id=line.item_id, serial_number__in=incoming
                    ).values_list("serial_number", flat=True)
                )
                if already_registered:
                    errors.append(
                        f"ردیف {index}: این شماره سریال‌ها قبلاً برای همین کالا ثبت شده‌اند: "
                        + "، ".join(sorted(already_registered))
                    )
        else:
            if line.quantity is None or line.quantity <= 0:
                errors.append(f"ردیف {index}: مقدار باید بزرگ‌تر از صفر باشد.")
            elif (
                not unit_allows_decimal(code=line.item.unit)
                and line.quantity != line.quantity.to_integral_value()
            ):
                errors.append(
                    f"ردیف {index}: مقدار برای واحد «{line.item.get_unit_display()}» باید عدد صحیح باشد."
                )

    if document.doc_type == DocumentType.ISSUE:
        if not (document.recipient_name or "").strip():
            errors.append("نام تحویل‌گیرنده الزامی است.")
        if not (document.issue_reason or "").strip():
            errors.append("علت خروج الزامی است.")
    if document.doc_type == DocumentType.ADJUSTMENT and not (
        document.adjustment_reason or ""
    ).strip():
        errors.append("علت اصلاح موجودی الزامی است.")

    return errors


# --------------------------------------------------------------------------
# ثبت قطعی
# --------------------------------------------------------------------------
def post_document(document_id: int, user) -> Document:
    """ثبت قطعی سند در یک تراکنش پایگاه‌داده.

    - افزودن/کاهش موجودی و رهگیری قطعه‌ها اتمی انجام می‌شود.
    - ردیف موجودی کالاها با select_for_update قفل می‌شود تا دو حواله هم‌زمان
      نتوانند موجودی را منفی کنند یا یک قطعه را دوباره خارج کنند.
    - فراخوانی دوباره روی سند قطعی، بی‌اثر و بی‌خطر است.
    """
    with transaction.atomic():
        document = Document.objects.select_for_update().get(pk=document_id)

        if not user.is_authenticated:
            raise PermissionDenied
        if document.status == DocumentStatus.POSTED:
            assert_can_post(document, user)
            return document

        assert_can_post(document, user)

        draft_errors = collect_draft_errors(document)
        if draft_errors:
            raise PostingError(
                message="سند قابل ثبت قطعی نیست.", errors={"lines": " ".join(draft_errors)}
            )

        lines = list(
            document.lines.select_related("item").order_by("item_id", "position", "id")
        )
        goods_return = getattr(document, "goods_return", None)
        if goods_return:
            source = GoodsRequest.objects.select_for_update().get(pk=goods_return.goods_request_id)
            if source.holder_id == user.pk:
                raise PermissionDenied
            if (document.doc_type != DocumentType.RECEIPT or goods_return.approved_at or
                    source.status != RequestStatus.DELIVERED or len(lines) != 1 or
                    lines[0].item_id != source.item_id or lines[0].signed_quantity() != goods_return.quantity or
                    document.related_document_id != getattr(getattr(source, "document", None), "pk", None)):
                raise PostingError("سند با درخواست مرجوعی مطابقت ندارد.")
            if lines[0].item.is_serial_tracked:
                selected = set(goods_return.units.values_list("pk", flat=True))
                entries = list(lines[0].unit_entries.values_list("unit_id", flat=True))
                if None in entries or len(entries) != len(selected) or set(entries) != selected:
                    raise PostingError("قطعه‌های سند با درخواست مرجوعی مطابقت ندارند.")
        req = None
        if document.doc_type == DocumentType.ISSUE:
            req = GoodsRequest.objects.select_for_update().get(pk=document.goods_request_id)
            if user.pk == req.requester_id or document.created_by_id == req.requester_id:
                raise PermissionDenied("ثبت خروج برای خود مجاز نیست.")
            recipient = User.objects.select_for_update().get(pk=req.requester_id)
            if not recipient.is_active or hasattr(recipient, "clearance"):
                raise PostingError("تحویل به فرد غیرفعال یا در حال تسویه مجاز نیست.")
            if req.quantity > (req.confirmed_quantity or req.requested_quantity):
                raise PostingError("مقدار خروج از مقدار مورد تأیید متقاضی بیشتر است.")
            if req.case_id and not req.reservation_active:
                raise PostingError("پیش از خروج، رزرو این درخواست را تمدید کنید.")
            item = Item.objects.select_for_update().filter(pk=req.item_id).first()
            is_arrived_purchase = bool(req.purchase and req.purchase_receipt_document_id)
            if (
                req.status != RequestStatus.READY
                or (req.purchase and not is_arrived_purchase)
                or not item
                or not item.is_active
                or len(lines) != 1
                or lines[0].item_id != req.item_id
                or -lines[0].signed_quantity() != req.quantity
            ):
                raise PostingError("این سند با درخواست آماده تحویل مطابقت ندارد.")
            if not is_arrived_purchase and (
                item.consumable is None
                or item.project_related is None
                or not item.approval_policy
                or req.policy_version != item.policy_version
            ):
                raise PostingError("این سند با درخواست آماده تحویل مطابقت ندارد.")

        # ترتیب پردازش: ابتدا اقلام افزایشی و سپس کاهشی، تا موجودی میانی منفی نشود.
        lines.sort(
            key=lambda line: (
                line.item_id,
                0 if line.signed_quantity() >= 0 else 1,
                line.position,
                line.id,
            )
        )

        item_ids = sorted({line.item_id for line in lines})
        list(Item.objects.select_for_update().filter(pk__in=item_ids).order_by("pk"))

        missing_balances = [
            ItemBalance(item_id=item_id)
            for item_id in item_ids
            if not ItemBalance.objects.filter(item_id=item_id).exists()
        ]
        if missing_balances:
            ItemBalance.objects.bulk_create(missing_balances, ignore_conflicts=True)

        balances = {
            balance.item_id: balance
            for balance in ItemBalance.objects.select_for_update()
            .filter(item_id__in=item_ids)
            .order_by("item_id")
        }

        # --- اعتبارسنجی قطعه‌های خروجی و قفل آن‌ها -----------------------------
        outgoing_unit_ids: list[int] = []
        for line in lines:
            if not line.item.is_serial_tracked:
                continue
            for entry in line.unit_entries.all():
                if entry.unit_id:
                    outgoing_unit_ids.append(entry.unit_id)

        locked_units: dict[int, ItemUnit] = {}
        if outgoing_unit_ids:
            if len(set(outgoing_unit_ids)) != len(outgoing_unit_ids):
                raise PostingError(
                    message="یک قطعه در چند ردیف سند انتخاب شده است.",
                    errors={"lines": "هر قطعه فقط یک بار می‌تواند در سند بیاید."},
                )
            locked = (
                ItemUnit.objects.select_for_update()
                .filter(pk__in=sorted(set(outgoing_unit_ids)))
                .order_by("pk")
            )
            locked_units = {unit.pk: unit for unit in locked}
            for unit_id in outgoing_unit_ids:
                unit = locked_units.get(unit_id)
                if unit is None:
                    raise PostingError(
                        message="قطعه انتخاب‌شده یافت نشد.",
                        errors={"lines": "قطعه انتخاب‌شده معتبر نیست."},
                    )
                expected_status = ItemUnitStatus.ISSUED if goods_return else ItemUnitStatus.IN_STOCK
                if unit.status != expected_status or (goods_return and unit.issued_document_id != document.related_document_id):
                    raise PostingError(
                        message=f"قطعه «{unit.internal_id}» در انبار موجود نیست (قبلاً خارج شده است).",
                        errors={"lines": f"قطعه {unit.internal_id} قابل خروج نیست."},
                    )

        # --- بررسی کفایت موجودی ----------------------------------------------
        net_delta: dict[int, Decimal] = {}
        for line in lines:
            net_delta[line.item_id] = net_delta.get(line.item_id, Decimal("0")) + line.signed_quantity()

        for item_id, delta in net_delta.items():
            balance = balances[item_id]
            if delta < 0 and balance.quantity + delta < reserved_quantity_for(item_id, req.pk if req else None):
                if balance.quantity + delta >= 0:
                    raise PostingError("خروج یا اصلاح، موجودی رزروشدهٔ درخواست دیگری را مصرف می‌کند.")
            if balance.quantity + delta < 0:
                item = Item.objects.get(pk=item_id)
                raise PostingError(
                    message=(
                        f"موجودی کالای «{item.name}» کافی نیست. "
                        f"موجودی فعلی: {balance.quantity} {item.get_unit_display()}، "
                        f"مقدار درخواستی خروج: {abs(delta)} {item.get_unit_display()}."
                    ),
                    errors={"lines": f"موجودی کالای «{item.name}» کافی نیست."},
                )

        # --- اعتبارسنجی مرجع قطعه‌ها ------------------------------------------
        for line in lines:
            if not line.item.is_serial_tracked:
                continue
            for entry in line.unit_entries.all():
                if entry.unit_id and entry.unit is not None:
                    if entry.unit.item_id != line.item_id:
                        raise PostingError(
                            message="قطعه انتخاب‌شده به کالای دیگری تعلق دارد.",
                            errors={"lines": "قطعه نامعتبر در سند."},
                        )

        now = timezone.now()
        reserved_ids: set[str] = set()
        running: dict[int, Decimal] = {
            item_id: balance.quantity for item_id, balance in balances.items()
        }

        for line in lines:
            delta = line.signed_quantity()

            if line.item.is_serial_tracked and delta > 0:
                # ساخت شناسه داخلی یکتا برای هر قطعه ورودی
                for entry in line.unit_entries.all().order_by("position", "id"):
                    if goods_return:
                        unit = locked_units[entry.unit_id]
                        unit.status = ItemUnitStatus.IN_STOCK
                        unit.save(update_fields=["status"])
                        StockLedgerEntry.objects.create(
                            item=line.item, document=document, line=line, unit=unit,
                            quantity_delta=Decimal("1"), balance_after=running[line.item_id] + Decimal("1"),
                            created_by=user if user.is_authenticated else None,
                        )
                        running[line.item_id] += Decimal("1")
                        continue
                    serial = (entry.serial_number or "").strip()
                    unit = ItemUnit.objects.create(
                        item=line.item,
                        internal_id=next_unit_internal_id(line.item, reserved_ids),
                        serial_number=serial,
                        status=ItemUnitStatus.IN_STOCK,
                        received_document=document,
                        received_at=now,
                        note=entry.note,
                    )
                    entry.unit = unit
                    entry.serial_number = serial
                    entry.save(update_fields=["unit", "serial_number"])
                    StockLedgerEntry.objects.create(
                        item=line.item,
                        document=document,
                        line=line,
                        unit=unit,
                        quantity_delta=Decimal("1"),
                        balance_after=running[line.item_id] + Decimal("1"),
                        created_by=user if user.is_authenticated else None,
                    )
                    running[line.item_id] += Decimal("1")

            elif line.item.is_serial_tracked and delta < 0:
                for entry in line.unit_entries.all().order_by("position", "id"):
                    unit = locked_units[entry.unit_id]
                    unit.status = ItemUnitStatus.ISSUED
                    unit.issued_document = document
                    unit.issued_at = now
                    unit.save(update_fields=["status", "issued_document", "issued_at"])
                    running[line.item_id] -= Decimal("1")
                    StockLedgerEntry.objects.create(
                        item=line.item,
                        document=document,
                        line=line,
                        unit=unit,
                        quantity_delta=Decimal("-1"),
                        balance_after=running[line.item_id],
                        created_by=user if user.is_authenticated else None,
                    )

            else:
                running[line.item_id] += delta
                StockLedgerEntry.objects.create(
                    item=line.item,
                    document=document,
                    line=line,
                    quantity_delta=delta,
                    balance_after=running[line.item_id],
                    created_by=user if user.is_authenticated else None,
                )

        for line in lines:
            balance = balances[line.item_id]
            delta = line.signed_quantity()
            cost = line.total_cost
            if goods_return:
                original = document.related_document.lines.get(item_id=line.item_id)
                if original.total_cost is not None:
                    cost = (original.total_cost * delta / original.effective_quantity()).quantize(Decimal(".0001"))
            if delta < 0:
                cost = None if balance.stock_value is None else (
                    balance.stock_value * -delta / balance.quantity
                ).quantize(Decimal(".0001"))
            if cost is not None and cost < 0:
                raise PostingError("بهای ردیف نمی‌تواند منفی باشد.")
            if line.total_cost != cost:
                line.total_cost = cost
                line.save(update_fields=["total_cost"])
            if not balance.quantity:
                balance.stock_value = Decimal("0")
            if balance.stock_value is None or cost is None:
                balance.stock_value = None
            else:
                balance.stock_value += cost if delta > 0 else -cost
            balance.quantity += delta
            if not balance.quantity:
                balance.stock_value = Decimal("0")

        for item_id, quantity in running.items():
            balance = balances[item_id]
            balance.quantity = quantity
            balance.save(update_fields=["quantity", "stock_value", "updated_at"])

        document.status = DocumentStatus.POSTED
        document.posted_by = user if user.is_authenticated else None
        document.posted_at = timezone.now()
        document._allow_posted_write = True
        document.save(
            update_fields=["status", "posted_by", "posted_at", "updated_at"]
        )
        audit(user, document.doc_type, document.number, goods_request=req, details={
            "document_id": document.pk, "before": DocumentStatus.DRAFT,
            "after": DocumentStatus.POSTED, "reason": document.adjustment_reason or document.issue_reason,
        })
        if req:
            transition(req, user, RequestStatus.DELIVERED, "delivered", document=document.number, signed=bool(req.case_id))
        return document


def assigned_unit_count(document: Document) -> int:
    return ItemUnit.objects.filter(received_document=document).count()
