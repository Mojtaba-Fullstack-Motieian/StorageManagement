from decimal import Decimal

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import DecimalField, Exists, OuterRef, Q, Value
from django.db.models.functions import Coalesce
from django.shortcuts import render
from django.views.decorators.http import require_GET

from .decorators import stock_required
from .forms import JalaliDateField, _apply_css
from .jalali import normalize_number
from .models import (ApprovalPolicy, Category, DocumentLine, DocumentStatus, Item, ItemClass,
                     ItemCondition, ItemImage, ItemUnit, Project, TrackingMode, Unit)


ANY = ("", "همه")
YES_NO = [ANY, ("yes", "بله"), ("no", "خیر")]
YES_NO_UNKNOWN = [*YES_NO, ("unknown", "مشخص نشده")]


class SearchDecimalField(forms.DecimalField):
    def to_python(self, value):
        return super().to_python(normalize_number(value).replace("٫", "."))


class ItemSearchForm(forms.Form):
    q = forms.CharField(label="جست‌وجوی کلی", required=False, widget=forms.TextInput(attrs={"placeholder": "بخشی از نام کالا، کد فنی یا کد سازنده"}))
    name = forms.CharField(label="نام کالا", required=False)
    internal_code = forms.CharField(label="کد فنی", required=False)
    manufacturer_model_code = forms.CharField(label="کد مدل سازنده", required=False)
    serial_number = forms.CharField(label="سریال خودکار کالا", required=False)
    unit_serial = forms.CharField(label="شناسه یا سریال قطعه", required=False)
    location = forms.CharField(label="مکان کالا", required=False)
    specifications = forms.CharField(label="متن مشخصات کالا", required=False)
    note = forms.CharField(label="متن توضیحات", required=False)
    category = forms.ChoiceField(label="دسته‌بندی", required=False)
    item_class = forms.ChoiceField(label="دسته کالا", required=False, choices=[ANY, *ItemClass.choices])
    condition = forms.ChoiceField(label="نو یا دست دوم", required=False, choices=[ANY, *ItemCondition.choices])
    tracking_mode = forms.ChoiceField(label="حالت رهگیری", required=False, choices=[ANY, *TrackingMode.choices])
    unit = forms.ChoiceField(label="واحد شمارش", required=False)
    is_active = forms.ChoiceField(label="وضعیت کالا", required=False, choices=[ANY, ("yes", "فعال"), ("no", "غیرفعال")])
    is_loan = forms.ChoiceField(label="کالای امانی", required=False, choices=YES_NO)
    loan_source = forms.CharField(label="منبع امانت", required=False)
    consumable = forms.ChoiceField(label="مصرفی", required=False, choices=YES_NO_UNKNOWN)
    project_related = forms.ChoiceField(label="مرتبط با پروژه", required=False, choices=YES_NO_UNKNOWN)
    project = forms.ChoiceField(label="پروژه", required=False)
    approval_policy = forms.ChoiceField(label="مجوز لازم برای خروج", required=False, choices=[ANY, *ApprovalPolicy.choices, ("unknown", "مشخص نشده")])
    stock_state = forms.ChoiceField(label="وضعیت موجودی", required=False, choices=[ANY, ("available", "دارای موجودی"), ("empty", "بدون موجودی")])
    stock_from = SearchDecimalField(label="موجودی از", required=False, min_value=0, max_digits=16, decimal_places=3)
    stock_to = SearchDecimalField(label="موجودی تا", required=False, min_value=0, max_digits=16, decimal_places=3)
    has_image = forms.ChoiceField(label="دارای تصویر", required=False, choices=YES_NO)
    has_movements = forms.ChoiceField(label="دارای گردش قطعی", required=False, choices=YES_NO)
    created_by = forms.ChoiceField(label="ثبت‌کننده کالا", required=False)
    created_from = JalaliDateField(label="تاریخ ثبت از", required=False)
    created_to = JalaliDateField(label="تاریخ ثبت تا", required=False)
    updated_from = JalaliDateField(label="تاریخ ویرایش از", required=False)
    updated_to = JalaliDateField(label="تاریخ ویرایش تا", required=False)
    sort = forms.ChoiceField(label="مرتب‌سازی", required=False, choices=[
        ("name", "نام کالا"), ("-created_at", "جدیدترین ثبت"), ("created_at", "قدیمی‌ترین ثبت"),
        ("-updated_at", "آخرین ویرایش"), ("stock_qty", "کمترین موجودی"),
        ("-stock_qty", "بیشترین موجودی"), ("internal_code", "کد فنی"),
    ])

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.categories = list(Category.objects.values("id", "parent_id", "name"))
        self.fields["category"].choices = [ANY, ("unknown", "بدون دسته‌بندی"), *[(str(row["id"]), row["name"]) for row in self.categories]]
        self.fields["project"].choices = [ANY, ("unknown", "بدون پروژه"), *[(str(row.pk), str(row)) for row in Project.objects.all()]]
        self.fields["unit"].choices = [ANY, *[(row.code, row.name) for row in Unit.objects.all()]]
        self.fields["created_by"].choices = [ANY, ("unknown", "نامشخص"), *[(str(row.pk), row.display_name) for row in get_user_model().objects.filter(items_created__isnull=False).distinct().order_by("username")]]
        _apply_css(self)

    def clean(self):
        cleaned = super().clean()
        for start, end in (("stock_from", "stock_to"), ("created_from", "created_to"), ("updated_from", "updated_to")):
            if cleaned.get(start) is not None and cleaned.get(end) is not None and cleaned[start] > cleaned[end]:
                self.add_error(end, "مقدار پایان نباید پیش از مقدار شروع باشد.")
        return cleaned


FILTER_GROUPS = [
    ("مشخصات و شناسه‌ها", ("name", "internal_code", "manufacturer_model_code", "serial_number", "unit_serial", "location", "specifications", "note")),
    ("نوع و وضعیت کالا", ("category", "item_class", "condition", "tracking_mode", "unit", "is_active", "is_loan", "loan_source", "consumable", "project_related", "project", "approval_policy")),
    ("موجودی و سوابق", ("stock_state", "stock_from", "stock_to", "has_image", "has_movements", "created_by", "created_from", "created_to", "updated_from", "updated_to", "sort")),
]


@login_required
@stock_required
@require_GET
def item_search(request):
    form = ItemSearchForm(request.GET or None)
    items = Item.objects.select_related("category", "project", "balance", "created_by").annotate(
        stock_qty=Coalesce("balance__quantity", Value(Decimal("0")), output_field=DecimalField(max_digits=16, decimal_places=3)),
        search_has_image=Exists(ItemImage.objects.filter(item_id=OuterRef("pk"))),
        search_has_movements=Exists(DocumentLine.objects.filter(item_id=OuterRef("pk"), document__status=DocumentStatus.POSTED)),
    )
    if form.is_bound and not form.is_valid():
        items = items.none()
    else:
        data = form.cleaned_data if form.is_bound else {}
        query = data.get("q")
        if query:
            items = items.filter(Q(name__icontains=query) | Q(internal_code__icontains=query) | Q(manufacturer_model_code__icontains=query))
        for field in ("name", "internal_code", "manufacturer_model_code", "serial_number", "location", "specifications", "note", "loan_source"):
            if data.get(field):
                items = items.filter(**{f"{field}__icontains": data[field]})
        if data.get("unit_serial"):
            units = ItemUnit.objects.filter(item_id=OuterRef("pk")).filter(Q(internal_id__icontains=data["unit_serial"]) | Q(serial_number__icontains=data["unit_serial"]))
            items = items.filter(Exists(units))
        for field in ("item_class", "condition", "tracking_mode", "unit"):
            if data.get(field):
                items = items.filter(**{field: data[field]})
        category = data.get("category")
        if category == "unknown":
            items = items.filter(category__isnull=True)
        elif category:
            children = {}
            for row in form.categories:
                children.setdefault(row["parent_id"], []).append(row["id"])
            pending = [int(category)]
            branch = set()
            while pending:
                current = pending.pop()
                if current not in branch:
                    branch.add(current)
                    pending.extend(children.get(current, ()))
            items = items.filter(category_id__in=branch)
        for field in ("project", "created_by"):
            if data.get(field):
                items = items.filter(**{f"{field}__isnull": True}) if data[field] == "unknown" else items.filter(**{f"{field}_id": data[field]})
        for field in ("is_active", "is_loan", "consumable", "project_related"):
            if data.get(field):
                value = None if data[field] == "unknown" else data[field] == "yes"
                items = items.filter(**{field: value})
        if data.get("approval_policy"):
            items = items.filter(Q(approval_policy__isnull=True) | Q(approval_policy="")) if data["approval_policy"] == "unknown" else items.filter(approval_policy=data["approval_policy"])
        if data.get("stock_state") == "available":
            items = items.filter(stock_qty__gt=0)
        elif data.get("stock_state") == "empty":
            items = items.filter(stock_qty=0)
        for field, lookup in (("stock_from", "stock_qty__gte"), ("stock_to", "stock_qty__lte"),
                              ("created_from", "created_at__date__gte"), ("created_to", "created_at__date__lte"),
                              ("updated_from", "updated_at__date__gte"), ("updated_to", "updated_at__date__lte")):
            if data.get(field) is not None:
                items = items.filter(**{lookup: data[field]})
        for field in ("has_image", "has_movements"):
            if data.get(field):
                items = items.filter(**{f"search_{field}": data[field] == "yes"})
        items = items.order_by(data.get("sort") or "name", "pk")
    page = Paginator(items, 25).get_page(request.GET.get("page") or 1)
    unit_names = dict(Unit.objects.values_list("code", "name"))
    for item in page:
        item.search_unit_name = unit_names.get(item.unit, item.unit)
    params = request.GET.copy()
    params.pop("page", None)
    groups = []
    for title, names in FILTER_GROUPS:
        fields = [form[name] for name in names]
        expanded = form.is_bound and any(
            field.errors or (field.value() and not (field.name == "sort" and field.value() == "name"))
            for field in fields
        )
        groups.append((title, fields, expanded))
    return render(request, "inventory/item_search.html", {"form": form, "groups": groups, "page_obj": page, "querystring": params.urlencode(), "search_categories": form.categories})
