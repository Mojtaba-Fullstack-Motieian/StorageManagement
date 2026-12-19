"""نمایش‌های سامانه انبار."""
from __future__ import annotations

import datetime as _dt
import mimetypes
import uuid
from decimal import Decimal
from pathlib import Path

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from accounts.models import Role
from . import services
from .decorators import not_viewer, roles_required, stock_required
from .workflow import audit
from .forms import CategoryForm, DocumentHeaderForm, DocumentLineFormSet, ItemForm, UnitForm
from .jalali import parse_jalali
from .models import (
    Category,
    Document,
    DocumentStatus,
    DocumentType,
    Item,
    ItemBalance,
    ItemImage,
    ItemUnitStatus,
    StockLedgerEntry,
    Unit,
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
    return queryset.select_related("balance", "created_by", "category")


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
    if request.user.can_post_inout:
        return stock_dashboard(request)
    if request.user.role == "finance":
        return redirect("inventory:requests_approvals")
    if request.user.can_manage_users or request.user.role == "employee":
        return redirect("inventory:requests_mine")
    return render(request, "inventory/legacy_role.html", status=403)


@login_required
@stock_required
def stock_dashboard(request):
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
    show_inactive = request.GET.get("inactive") == "1"

    items = _items_with_stock()
    if query:
        items = items.filter(
            Q(name__icontains=query)
            | Q(internal_code__icontains=query)
            | Q(manufacturer_model_code__icontains=query)
        )
    if not show_inactive:
        items = items.filter(is_active=True)
    page, querystring = _paginate(request, items.order_by("name"))
    return render(
        request,
        "inventory/item_list.html",
        {
            "page_obj": page,
            "query": query,
            "show_inactive": show_inactive,
            "incomplete_items": Item.objects.filter(Q(approval_policy__isnull=True) | Q(approval_policy="") | Q(consumable__isnull=True) | Q(project_related__isnull=True))
            if request.user.can_post_inout and not (query or show_inactive) else (),
            "querystring": querystring,
        },
    )


@login_required
@roles_required(Role.STOREKEEPER)
@require_http_methods(["GET", "POST"])
@transaction.atomic
def categories(request, pk=None):
    category = get_object_or_404(Category.objects.select_for_update(), pk=pk) if pk else None
    before = {"name": category.name, "active": category.is_active, "parent": category.parent_id} if category else None
    form = CategoryForm(request.POST if request.method == "POST" else None, instance=category)
    if form.is_valid():
        saved = form.save(commit=False)
        if category is None:
            saved.created_by = request.user
        saved.save()
        audit(request.user, "category_updated" if pk else "category_created", f"CATEGORY-{saved.pk}",
              details={"before": before, "after": {"name": saved.name, "active": saved.is_active, "parent": saved.parent_id}})
        messages.success(request, "دسته‌بندی کالا ذخیره شد.")
        return redirect("inventory:categories")
    return render(request, "inventory/category_form.html", {
        "title": "دسته‌بندی کالاها",
        "form": form,
        "category_tree": form.category_tree,
        "categories": Category.objects.select_related("parent").order_by("name"),
    })


@login_required
@roles_required(Role.STOREKEEPER)
@require_http_methods(["GET", "POST"])
@transaction.atomic
def units(request, pk=None):
    unit = get_object_or_404(Unit.objects.select_for_update(), pk=pk) if pk else None
    before = {"name": unit.name, "active": unit.is_active} if unit else None
    form = UnitForm(request.POST if request.method == "POST" else None, instance=unit)
    if form.is_valid():
        saved = form.save(commit=False)
        if unit is None:
            saved.created_by = request.user
        saved.save()
        audit(request.user, "unit_updated" if pk else "unit_created", f"UNIT-{saved.pk}",
              details={"before": before, "after": {"name": saved.name, "active": saved.is_active}})
        messages.success(request, "واحد شمارش ذخیره شد.")
        return redirect("inventory:units")
    return render(request, "inventory/unit_form.html", {
        "title": "واحدهای شمارش",
        "form": form,
        "units": Unit.objects.order_by("name"),
    })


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
    next_url = (request.POST.get("next") or request.GET.get("next") or "").strip()
    if not (next_url.startswith("/") and not next_url.startswith("//")):
        next_url = ""
    form = ItemForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        item = form.save(commit=False)
        item.created_by = request.user
        item.save()
        ItemBalance.objects.get_or_create(item=item)
        audit(request.user, "item_created", item.internal_code, details={"item_id": item.pk})
        messages.success(request, f"کالای «{item.name}» ثبت شد.")
        if next_url:
            sep = "&" if "?" in next_url else "?"
            return redirect(f"{next_url}{sep}item={item.pk}")
        return redirect("inventory:item_detail", pk=item.pk)
    return render(
        request,
        "inventory/item_form.html",
        {"form": form, "title": "کالای جدید", "item": None, "next_url": next_url,
         "category_tree": list(Category.objects.values("id", "parent_id", "name"))},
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
        {"form": form, "title": f"ویرایش {item.name}", "item": item,
         "category_tree": list(Category.objects.values("id", "parent_id", "name"))},
    )


IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
IMAGE_MAX_BYTES = 10 * 1024 * 1024


@login_required
@stock_required
def item_images(request, pk):
    """گالری تصاویر کالا؛ فقط انباردار و مدیرعامل."""
    item = get_object_or_404(Item, pk=pk)
    return render(
        request,
        "inventory/item_images.html",
        {
            "item": item,
            "images": item.images.select_related("uploaded_by"),
            "can_upload": request.user.can_post_inout,
        },
    )


@login_required
@roles_required(Role.STOREKEEPER)
@require_POST
def item_image_upload(request, pk):
    """بارگذاری چند تصویر برای یک کالا؛ فقط انباردار."""
    item = get_object_or_404(Item, pk=pk)
    files = request.FILES.getlist("images")
    if not files:
        messages.error(request, "هیچ فایلی انتخاب نشده است.")
        return redirect("inventory:item_images", pk=item.pk)
    saved = 0
    for upload in files:
        suffix = Path(upload.name or "").suffix.lower()
        if suffix not in IMAGE_EXTENSIONS:
            messages.error(request, f"فایل «{upload.name}» تصویر مجاز نیست (jpg، png، webp یا gif).")
            continue
        if upload.size > IMAGE_MAX_BYTES:
            messages.error(request, f"حجم فایل «{upload.name}» بیش از ۱۰ مگابایت است.")
            continue
        ItemImage.objects.create(item=item, image=upload, uploaded_by=request.user)
        saved += 1
    if saved:
        audit(request.user, "item_images_uploaded", item.internal_code, details={"item_id": item.pk, "count": saved})
        messages.success(request, f"{saved} تصویر برای «{item.name}» ذخیره شد.")
    return redirect("inventory:item_images", pk=item.pk)


@login_required
@roles_required(Role.STOREKEEPER)
@require_POST
def item_image_delete(request, pk):
    """حذف تصویر کالا؛ فقط انباردار."""
    image = get_object_or_404(ItemImage.objects.select_related("item"), pk=pk)
    item = image.item
    image.image.delete(save=False)
    image.delete()
    audit(request.user, "item_image_deleted", item.internal_code, details={"item_id": item.pk})
    messages.success(request, "تصویر حذف شد.")
    return redirect("inventory:item_images", pk=item.pk)


@login_required
@stock_required
def item_image_file(request, pk):
    """ارسال فایل تصویر با کنترل دسترسی؛ فقط انباردار و مدیرعامل."""
    image = get_object_or_404(ItemImage, pk=pk)
    try:
        handle = image.image.open("rb")
    except FileNotFoundError:
        raise Http404("فایل تصویر یافت نشد.")
    content_type = mimetypes.guess_type(image.image.name)[0] or "application/octet-stream"
    return FileResponse(handle, content_type=content_type)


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
        "item_meta": item_meta,
        "document_categories": list(Category.objects.filter(is_active=True).values("id", "parent_id", "name")),
        "item_categories": {item.pk: item.category_id for item in items},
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
    if doc_type == DocumentType.OPENING:
        raise PermissionDenied("ثبت سند موجودی افتتاحیه جدید غیرفعال شده است.")
    if doc_type == DocumentType.ADJUSTMENT:
        messages.info(request, "اصلاح موجودی باید به صورت درخواست برای تأیید مدیرعامل ثبت شود.")
        return redirect("inventory:adjustment_create")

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
    show_inactive = request.GET.get("inactive") == "1"

    items = _items_with_stock()
    if query:
        items = items.filter(
            Q(name__icontains=query)
            | Q(internal_code__icontains=query)
            | Q(manufacturer_model_code__icontains=query)
        )
    if not show_inactive:
        items = items.filter(is_active=True)
    rows = list(items.order_by("name"))
    reserved_map = services.reserved_quantities_map([it.pk for it in rows])
    reservations_by_item = {}
    for req in services.reserved_queryset().filter(item_id__in=[it.pk for it in rows]).select_related("requester", "case"):
        reservations_by_item.setdefault(req.item_id, []).append(req)
    for it in rows:
        res_val = reserved_map.get(it.pk, Decimal("0"))
        it.reserved_stock = res_val
        it.free_stock = max(Decimal("0"), it.stock - res_val)
        it.reservation_list = reservations_by_item.get(it.pk, [])
    return render(
        request,
        "inventory/report_stock.html",
        {
            "rows": rows,
            "query": query,
            "show_inactive": show_inactive,
            "generated_at": timezone.localtime(),
        },
    )


@login_required
@stock_required
def report_movements(request):
    entries = StockLedgerEntry.objects.select_related(
        "item", "document", "unit", "created_by", "line"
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
