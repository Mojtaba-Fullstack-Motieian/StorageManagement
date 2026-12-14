"""نمایش‌های سامانه انبار."""
from __future__ import annotations

import datetime as _dt
import json
import uuid
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Count, F, Q, Value
from django.db.models.functions import Coalesce
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from . import services
from .decorators import not_viewer, stock_required
from .workflow import audit
from .forms import DocumentHeaderForm, DocumentLineFormSet, ItemForm
from .jalali import parse_jalali
from .models import (
    Document,
    DocumentStatus,
    DocumentType,
    Item,
    ItemBalance,
    ItemUnitStatus,
    StockLedgerEntry,
)

DOC_TYPE_SLUGS = {
    "opening": DocumentType.OPENING,
    "receipt": DocumentType.RECEIPT,
    "issue": DocumentType.ISSUE,
    "adjustment": DocumentType.ADJUSTMENT,
}
SLUG_BY_DOC_TYPE = {value: key for key, value in DOC_TYPE_SLUGS.items()}

PAGE_SIZE = 25


def _items_with_stock(queryset=None):
    queryset = queryset if queryset is not None else Item.objects.all()
    return queryset.select_related("balance", "created_by")


def _parse_date_param(raw):
    if not raw:
        return None
    try:
        return parse_jalali(raw)
    except ValueError:
        return None


def _paginate(request, queryset, per_page=PAGE_SIZE):
    paginator = Paginator(queryset, per_page)
    page = paginator.get_page(request.GET.get("page") or 1)
    params = request.GET.copy()
    params.pop("page", None)
    return page, params.urlencode()


@login_required
def dashboard(request):
    if request.user.can_post_inout or request.user.is_manager_role:
        return stock_dashboard(request)
    if request.user.can_manage_users or request.user.role == "employee":
        return redirect("inventory:requests_mine")
    return render(request, "inventory/legacy_role.html", status=403)


@login_required
@stock_required
def stock_dashboard(request):
    low_stock_items = (
        _items_with_stock(Item.objects.filter(is_active=True))
        .annotate(stock_qty=Coalesce("balance__quantity", Value(Decimal("0"))))
        .filter(stock_qty__lte=F("min_stock"))
        .order_by("stock_qty", "name")[:10]
    )
    recent_documents = (
        Document.objects.select_related("created_by", "posted_by")
        .annotate(line_count=Count("lines"))
        .order_by("-created_at")[:8]
    )
    recent_movements = StockLedgerEntry.objects.select_related("item", "document").order_by("-id")[
        :10
    ]
    totals = Item.objects.filter(is_active=True).aggregate(
        total=Count("id"),
        serial_count=Count("id", filter=Q(tracking_mode="serial")),
    )
    return render(
        request,
        "inventory/dashboard.html",
        {
            "low_stock_items": low_stock_items,
            "recent_documents": recent_documents,
            "recent_movements": recent_movements,
            "item_total": totals["total"],
            "serial_total": totals["serial_count"],
            "draft_count": Document.objects.filter(status=DocumentStatus.DRAFT).count(),
        },
    )


@login_required
@stock_required
def item_list(request):
    query = (request.GET.get("q") or "").strip()
    low_only = request.GET.get("low") == "1"
    show_inactive = request.GET.get("inactive") == "1"

    items = _items_with_stock().annotate(
        stock_qty=Coalesce("balance__quantity", Value(Decimal("0")))
    )
    if query:
        items = items.filter(
            Q(name__icontains=query)
            | Q(internal_code__icontains=query)
            | Q(manufacturer_model_code__icontains=query)
        )
    if not show_inactive:
        items = items.filter(is_active=True)
    if low_only:
        items = items.filter(stock_qty__lte=F("min_stock"))

    page, querystring = _paginate(request, items.order_by("name"))
    return render(
        request,
        "inventory/item_list.html",
        {
            "page_obj": page,
            "query": query,
            "low_only": low_only,
            "show_inactive": show_inactive,
            "incomplete_items": Item.objects.filter(Q(approval_policy__isnull=True) | Q(approval_policy="") | Q(consumable__isnull=True) | Q(project_related__isnull=True))
            if request.user.can_post_inout and not (query or low_only or show_inactive) else (),
            "querystring": querystring,
        },
    )


@login_required
@stock_required
def item_detail(request, pk):
    item = get_object_or_404(_items_with_stock(), pk=pk)
    ledger = (
        StockLedgerEntry.objects.filter(item=item)
        .select_related("document", "unit", "created_by")
        .order_by("-id")
    )
    page, querystring = _paginate(request, ledger, per_page=20)
    units = None
    if item.is_serial_tracked:
        units = item.units.select_related("received_document", "issued_document").order_by(
            "status", "internal_id"
        )
    return render(
        request,
        "inventory/item_detail.html",
        {"item": item, "page_obj": page, "querystring": querystring, "units": units},
    )


@login_required
@not_viewer
@require_http_methods(["GET", "POST"])
@transaction.atomic
def item_create(request):
    form = ItemForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        item = form.save(commit=False)
        item.created_by = request.user
        item.save()
        ItemBalance.objects.get_or_create(item=item)
        audit(request.user, "item_created", item.internal_code, details={"item_id": item.pk})
        messages.success(request, f"کالای «{item.name}» ثبت شد.")
        return redirect("inventory:item_detail", pk=item.pk)
    return render(
        request,
        "inventory/item_form.html",
        {"form": form, "title": "کالای جدید", "item": None},
    )


@login_required
@not_viewer
@require_http_methods(["GET", "POST"])
@transaction.atomic
def item_edit(request, pk):
    item = get_object_or_404(Item.objects.select_for_update(), pk=pk)
    previous = {"policy": item.approval_policy, "project": item.project_id, "active": item.is_active}
    form = ItemForm(request.POST or None, instance=item)
    if request.method == "POST" and form.is_valid():
        item = form.save(commit=False)
        current = {"policy": item.approval_policy, "project": item.project_id, "active": item.is_active}
        if previous["policy"] != current["policy"] or previous["active"] != current["active"]:
            item.policy_version += 1
        item.save()
        audit(request.user, "item_updated", item.internal_code, details={"item_id": item.pk, "before": previous, "after": current})
        messages.success(request, "تغییرات کالا ذخیره شد.")
        return redirect("inventory:item_detail", pk=item.pk)
    return render(
        request,
        "inventory/item_form.html",
        {"form": form, "title": f"ویرایش {item.name}", "item": item},
    )


@login_required
@require_GET
@stock_required
def item_units_api(request, pk):
    """قطعه‌های موجود یک کالای رهگیری‌شده برای انتخاب در فرم خروج."""
    item = get_object_or_404(Item, pk=pk)
    if not item.is_serial_tracked:
        return JsonResponse({"units": [], "tracking_mode": item.tracking_mode})
    query = (request.GET.get("q") or "").strip()
    units = item.units.filter(status=ItemUnitStatus.IN_STOCK)
    if query:
        units = units.filter(
            Q(internal_id__icontains=query) | Q(serial_number__icontains=query)
        )
    return JsonResponse(
        {
            "tracking_mode": item.tracking_mode,
            "units": [
                {
                    "id": unit.pk,
                    "internal_id": unit.internal_id,
                    "serial_number": unit.serial_number,
                    "label": str(unit),
                }
                for unit in units.order_by("internal_id")[:300]
            ],
        }
    )


@login_required
@stock_required
def document_list(request):
    documents = Document.objects.select_related("created_by", "posted_by").annotate(
        line_count=Count("lines")
    )
    doc_type = request.GET.get("type") or ""
    status = request.GET.get("status") or ""
    query = (request.GET.get("q") or "").strip()
    date_from = _parse_date_param(request.GET.get("from"))
    date_to = _parse_date_param(request.GET.get("to"))

    if doc_type in DOC_TYPE_SLUGS.values():
        documents = documents.filter(doc_type=doc_type)
    if status in (DocumentStatus.DRAFT, DocumentStatus.POSTED):
        documents = documents.filter(status=status)
    if query:
        documents = documents.filter(
            Q(number__icontains=query)
            | Q(paper_number__icontains=query)
            | Q(recipient_name__icontains=query)
            | Q(note__icontains=query)
            | Q(lines__item__name__icontains=query)
            | Q(lines__item__internal_code__icontains=query)
        ).distinct()
    if date_from:
        documents = documents.filter(date__gte=date_from)
    if date_to:
        documents = documents.filter(date__lte=date_to)

    page, querystring = _paginate(request, documents.order_by("-date", "-id"))
    return render(
        request,
        "inventory/document_list.html",
        {
            "page_obj": page,
            "querystring": querystring,
            "doc_types": DocumentType.choices,
            "statuses": DocumentStatus.choices,
            "selected": {
                "type": doc_type,
                "status": status,
                "q": query,
                "from": request.GET.get("from", ""),
                "to": request.GET.get("to", ""),
            },
        },
    )


def _document_form_context(document, doc_type, header_form, formset, mode):
    items = Item.objects.filter(is_active=True).order_by("name")
    stock_map = {
        row["item_id"]: str(row["quantity"] or 0)
        for row in ItemBalance.objects.values("item_id", "quantity")
    }
    item_meta = {
        str(item.pk): {
            "name": item.name,
            "code": item.internal_code,
            "unit": item.get_unit_display(),
            "tracking": item.tracking_mode,
            "is_serial": item.is_serial_tracked,
            "stock": stock_map.get(item.pk, "0"),
        }
        for item in items
    }
    return {
        "document": document,
        "doc_type": doc_type,
        "doc_type_slug": SLUG_BY_DOC_TYPE[doc_type],
        "doc_type_label": DocumentType(doc_type).label,
        "header_form": header_form,
        "formset": formset,
        "item_meta_json": json.dumps(item_meta, ensure_ascii=False),
        "mode": mode,
        "is_opening": doc_type == DocumentType.OPENING,
        "is_issue": doc_type == DocumentType.ISSUE,
        "is_adjustment": doc_type == DocumentType.ADJUSTMENT,
    }


def _non_empty_forms(formset):
    deleted = set(formset.deleted_forms)
    return [
        form
        for form in formset.forms
        if form not in deleted and (form.has_changed() or form.instance.pk)
    ]


def _save_lines(formset, document):
    instances = formset.save(commit=False)
    deleted = list(formset.deleted_objects)
    for obj in deleted:
        obj.delete()
    for position, line in enumerate(instances):
        line.document = document
        line.position = position
        line.save()
    for form in formset.forms:
        if form.instance.pk and form.instance not in deleted:
            form.save_unit_entries(form.instance)


@login_required
@not_viewer
@require_http_methods(["GET", "POST"])
def document_create(request, doc_type_slug):
    if doc_type_slug not in DOC_TYPE_SLUGS:
        raise Http404("نوع سند ناشناخته است.")
    doc_type = DOC_TYPE_SLUGS[doc_type_slug]
    if doc_type == DocumentType.ISSUE:
        return redirect("inventory:requests_ready")

    if request.method == "POST":
        token = (request.POST.get("submission_token") or "").strip()
        if len(token) != 32:
            token = uuid.uuid4().hex
        existing = Document.objects.filter(submission_token=token).first()
        if existing:
            messages.info(
                request,
                "این فرم قبلاً ثبت شده بود؛ همان سند باز شد تا دوباره ثبت نشود.",
            )
            return redirect("inventory:document_confirm", pk=existing.pk)

        document = Document(
            doc_type=doc_type,
            date=timezone.localdate(),
            submission_token=token,
            created_by=request.user,
        )
        header_form = DocumentHeaderForm(request.POST, instance=document, doc_type=doc_type)
        formset = DocumentLineFormSet(
            request.POST, instance=document, form_kwargs={"doc_type": doc_type}
        )
        lines_ok = bool(_non_empty_forms(formset))
        if header_form.is_valid() and formset.is_valid() and lines_ok:
            try:
                with transaction.atomic():
                    document = header_form.save(commit=False)
                    document.doc_type = doc_type
                    document.created_by = request.user
                    document.number = services.next_document_number(doc_type, document.date)
                    document.status = DocumentStatus.DRAFT
                    document.save()
                    _save_lines(formset, document)
            except IntegrityError:
                existing = Document.objects.filter(submission_token=token).first()
                if existing:
                    messages.info(request, "این سند قبلاً ثبت شده بود.")
                    return redirect("inventory:document_confirm", pk=existing.pk)
                raise
            messages.success(
                request,
                f"پیش‌نویس سند {document.number} ذخیره شد. موجودی تا ثبت قطعی تغییر نمی‌کند.",
            )
            return redirect("inventory:document_confirm", pk=document.pk)
        messages.error(request, "سند ذخیره نشد؛ خطاهای فرم را برطرف کنید.")
    else:
        document = Document(
            doc_type=doc_type,
            date=timezone.localdate(),
            submission_token=uuid.uuid4().hex,
            created_by=request.user,
        )
        header_form = DocumentHeaderForm(instance=document, doc_type=doc_type)
        formset = DocumentLineFormSet(instance=document, form_kwargs={"doc_type": doc_type})

    return render(
        request,
        "inventory/document_form.html",
        _document_form_context(document, doc_type, header_form, formset, "create"),
    )


@login_required
@stock_required
def document_detail(request, pk):
    document = get_object_or_404(
        Document.objects.select_related("created_by", "posted_by", "related_document"), pk=pk
    )
    return render(
        request,
        "inventory/document_detail.html",
        {
            "document": document,
            "lines": document.lines.select_related("item").prefetch_related("unit_entries__unit"),
            "can_post": services.user_can_post(document, request.user) and document.is_draft,
        },
    )


@login_required
@not_viewer
@require_http_methods(["GET", "POST"])
def document_edit(request, pk):
    document = get_object_or_404(Document, pk=pk)
    if not document.is_draft:
        raise PermissionDenied(
            "سند قطعی قابل ویرایش نیست؛ برای اصلاح آن یک سند «اصلاح موجودی» ثبت کنید."
        )
    doc_type = document.doc_type

    if request.method == "POST":
        header_form = DocumentHeaderForm(request.POST, instance=document, doc_type=doc_type)
        formset = DocumentLineFormSet(
            request.POST, instance=document, form_kwargs={"doc_type": doc_type}
        )
        lines_ok = bool(_non_empty_forms(formset))
        if header_form.is_valid() and formset.is_valid() and lines_ok:
            with transaction.atomic():
                document = header_form.save()
                _save_lines(formset, document)
            messages.success(request, "پیش‌نویس سند به‌روزرسانی شد.")
            return redirect("inventory:document_confirm", pk=document.pk)
        messages.error(request, "سند ذخیره نشد؛ خطاهای فرم را برطرف کنید.")
    else:
        header_form = DocumentHeaderForm(instance=document, doc_type=doc_type)
        formset = DocumentLineFormSet(instance=document, form_kwargs={"doc_type": doc_type})

    return render(
        request,
        "inventory/document_form.html",
        _document_form_context(document, doc_type, header_form, formset, "edit"),
    )


def _document_summary(document):
    summary = []
    for line in document.lines.select_related("item").prefetch_related("unit_entries__unit"):
        entries = list(line.unit_entries.all())
        summary.append(
            {
                "line": line,
                "effective": line.effective_quantity(),
                "signed": line.signed_quantity(),
                "serials": [entry.serial_number for entry in entries if entry.serial_number],
                "unit_labels": [str(entry.unit) for entry in entries if entry.unit],
            }
        )
    return summary


@login_required
@not_viewer
def document_confirm(request, pk):
    document = get_object_or_404(Document, pk=pk)
    if not document.is_draft:
        return redirect("inventory:document_detail", pk=document.pk)
    return render(
        request,
        "inventory/document_confirm.html",
        {
            "document": document,
            "summary": _document_summary(document),
            "can_post": services.user_can_post(document, request.user),
        },
    )


@login_required
@not_viewer
@require_POST
def document_post(request, pk):
    document = get_object_or_404(Document, pk=pk)
    if not document.is_draft:
        messages.info(request, "این سند قبلاً ثبت قطعی شده است.")
        return redirect("inventory:document_detail", pk=document.pk)
    try:
        posted = services.post_document(document.pk, request.user)
    except PermissionDenied as exc:
        messages.error(request, str(exc))
        return redirect("inventory:document_confirm", pk=document.pk)
    except services.PostingError as exc:
        for message in exc.all_messages():
            messages.error(request, message)
        return redirect("inventory:document_confirm", pk=document.pk)
    messages.success(
        request, f"سند {posted.number} ثبت قطعی شد و موجودی به‌روزرسانی گردید."
    )
    return redirect("inventory:document_detail", pk=posted.pk)


@login_required
@require_POST
def document_delete(request, pk):
    if not request.user.can_post_inout:
        raise PermissionDenied("حذف پیش‌نویس فقط برای انباردار مجاز است.")
    document = get_object_or_404(Document, pk=pk)
    if not document.is_draft:
        raise PermissionDenied("سند قطعی قابل حذف نیست.")
    number = document.number
    document.delete()
    messages.success(request, f"پیش‌نویس سند {number} حذف شد.")
    return redirect("inventory:document_list")


@login_required
@stock_required
def report_stock(request):
    query = (request.GET.get("q") or "").strip()
    low_only = request.GET.get("low") == "1"
    show_inactive = request.GET.get("inactive") == "1"

    items = _items_with_stock().annotate(
        stock_qty=Coalesce("balance__quantity", Value(Decimal("0")))
    )
    if query:
        items = items.filter(
            Q(name__icontains=query)
            | Q(internal_code__icontains=query)
            | Q(manufacturer_model_code__icontains=query)
        )
    if not show_inactive:
        items = items.filter(is_active=True)
    if low_only:
        items = items.filter(stock_qty__lte=F("min_stock"))

    rows = list(items.order_by("name"))
    return render(
        request,
        "inventory/report_stock.html",
        {
            "rows": rows,
            "query": query,
            "low_only": low_only,
            "show_inactive": show_inactive,
            "generated_at": timezone.localtime(),
        },
    )


@login_required
@stock_required
def report_movements(request):
    entries = StockLedgerEntry.objects.select_related(
        "item", "document", "unit", "created_by"
    )
    doc_type = request.GET.get("type") or ""
    item_id = request.GET.get("item") or ""
    query = (request.GET.get("q") or "").strip()
    date_from = _parse_date_param(request.GET.get("from"))
    date_to = _parse_date_param(request.GET.get("to"))

    if doc_type in DOC_TYPE_SLUGS.values():
        entries = entries.filter(document__doc_type=doc_type)
    if item_id.isdigit():
        entries = entries.filter(item_id=int(item_id))
    if query:
        entries = entries.filter(
            Q(item__name__icontains=query)
            | Q(item__internal_code__icontains=query)
            | Q(document__number__icontains=query)
            | Q(unit__internal_id__icontains=query)
            | Q(unit__serial_number__icontains=query)
        )
    if date_from:
        entries = entries.filter(document__date__gte=date_from)
    if date_to:
        entries = entries.filter(document__date__lte=date_to)

    page, querystring = _paginate(request, entries.order_by("-id"), per_page=50)
    return render(
        request,
        "inventory/report_movements.html",
        {
            "page_obj": page,
            "querystring": querystring,
            "doc_types": DocumentType.choices,
            "items": Item.objects.order_by("name"),
            "selected": {
                "type": doc_type,
                "item": item_id,
                "q": query,
                "from": request.GET.get("from", ""),
                "to": request.GET.get("to", ""),
            },
            "generated_at": timezone.localtime(),
        },
    )
