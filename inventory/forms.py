"""فرم‌های کالا و اسناد انبار."""
from __future__ import annotations

import datetime as _dt
import json
from decimal import Decimal

from django import forms
from django.core.exceptions import ValidationError
from django.forms import formset_factory, inlineformset_factory

from .jalali import format_jalali, normalize_number, parse_jalali
from .models import (
    Category,
    Document,
    DocumentLine,
    DocumentLineUnit,
    DocumentStatus,
    DocumentType,
    GoodsRequest,
    Item,
    ItemClass,
    ItemCondition,
    ItemUnit,
    ItemUnitStatus,
    LineDirection,
    RequestStatus,
    TrackingMode,
    Unit,
    UnitOfMeasure,
    unit_allows_decimal,
)


class JalaliDateInput(forms.TextInput):
    def __init__(self, attrs=None):
        default = {
            "placeholder": "1403/05/12",
            "inputmode": "numeric",
            "autocomplete": "off",
            "dir": "ltr",
            "class": "form-input jalali-date",
        }
        if attrs:
            default.update(attrs)
        super().__init__(default)


class JalaliDateField(forms.Field):
    """فیلد تاریخ شمسی با ورودی رشته‌ای."""

    widget = JalaliDateInput

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("widget", JalaliDateInput)
        super().__init__(*args, **kwargs)

    def to_python(self, value):
        if value in self.empty_values:
            return None
        if isinstance(value, _dt.date):
            return value
        try:
            return parse_jalali(value)
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc

    def prepare_value(self, value):
        if isinstance(value, _dt.date):
            return format_jalali(value)
        return value or ""


def _apply_css(form) -> None:
    for field in form.fields.values():
        if isinstance(field.widget, forms.CheckboxInput):
            field.widget.attrs.setdefault("class", "form-check")
        elif isinstance(field.widget, forms.Select):
            field.widget.attrs.setdefault("class", "form-select")
        elif isinstance(field.widget, forms.HiddenInput):
            continue
        else:
            field.widget.attrs.setdefault("class", "form-input")


class ItemForm(forms.ModelForm):
    consumable = forms.TypedChoiceField(label="مصرفی است؟", choices=[("", "انتخاب کنید"), ("1", "بله"), ("0", "خیر")], coerce=lambda value: value in ("1", True))
    project_related = forms.TypedChoiceField(label="مرتبط با پروژه است؟", choices=[("", "انتخاب کنید"), ("1", "بله"), ("0", "خیر")], coerce=lambda value: value in ("1", True))
    unit = forms.ChoiceField(label="واحد شمارش")

    class Meta:
        model = Item
        fields = [
            "name",
            "category",
            "item_class",
            "condition",
            "is_loan",
            "loan_source",
            "consumable",
            "project_related",
            "project",
            "approval_policy",
            "internal_code",
            "manufacturer_model_code",
            "location",
            "specifications",
            "unit",
            "tracking_mode",
            "is_active",
            "note",
        ]
        labels = {
            "name": "نام کالا",
            "category": "دسته‌بندی کالا",
            "item_class": "دسته کالا (تخصصی/عمومی)",
            "condition": "وضعیت کالا (نو/دست دوم)",
            "is_loan": "کالا امانتی است؟",
            "loan_source": "امانت از کجا",
            "internal_code": "کد فنی (یکتا، ورود انباردار)",
            "manufacturer_model_code": "کد مدل سازنده",
            "location": "مکان کالا",
            "specifications": "مشخصات کامل کالا",
            "unit": "واحد شمارش",
            "tracking_mode": "حالت رهگیری",
            "is_active": "فعال",
            "note": "توضیحات",
        }
        help_texts = {
            "location": "مکان نگهداری کالا در انبار؛ متن فارسی یا انگلیسی، با یا بدون عدد (فقط انباردار می‌بیند).",
            "is_loan": "اگر کالا امانتی است، تیک بزنید و منبع امانت را بنویسید؛ این اطلاعات برای متقاضی و تأییدکنندگان نمایش داده می‌شود.",
            "loan_source": "نام شخص یا سازمانی که کالا از آن امانت گرفته شده است.",
            "specifications": (
                "برای کالای تخصصی الزامی است؛ بدون محدودیت طول. این متن هنگام درخواست "
                "برای تأیید به متقاضی ارسال می‌شود."
            ),
            "manufacturer_model_code": (
                "برای کالای تخصصی الزامی است. کد مدل ممکن است روی چند قطعه یکسان تکرار شود. "
                "این فیلد با شماره سریال یکتای هر قطعه تفاوت دارد."
            ),
            "tracking_mode": (
                "«تعدادی»: در ورود و خروج فقط مقدار ثبت می‌شود. "
                "«رهگیری تک‌قطعه‌ای»: برای هر قطعه شناسه داخلی یکتا ساخته می‌شود. "
                "پس از اولین گردش قطعی امکان تغییر این گزینه وجود ندارد."
            ),
        }

    def __init__(self, *args, pending_purchase_request_id=None, **kwargs):
        from django.db.models import Q
        from .models import Project
        super().__init__(*args, **kwargs)
        self.pending_purchase_request_id = pending_purchase_request_id
        unit_choices = [(unit.code, unit.name) for unit in Unit.objects.filter(is_active=True)]
        if self.instance.pk and self.instance.unit and self.instance.unit not in {code for code, _ in unit_choices}:
            unit_choices.append((self.instance.unit, self.instance.get_unit_display()))
        self.fields["unit"].choices = unit_choices
        self.fields["unit"].initial = self.instance.unit or UnitOfMeasure.PIECE
        self.fields["condition"].required = False
        self.fields["approval_policy"].required = True
        self.fields["category"].required = True
        self.fields["category"].error_messages["required"] = "دسته‌بندی کالا را انتخاب کنید."
        self.fields["item_class"].required = True
        self.fields["category"].queryset = Category.objects.filter(
            Q(is_active=True) | Q(pk=self.instance.category_id)
        )
        self.fields["category"].empty_label = "— انتخاب دسته —"
        self.fields["project"].queryset = Project.objects.filter(Q(is_active=True) | Q(pk=self.instance.project_id))
        for field in ("consumable", "project_related"):
            value = getattr(self.instance, field)
            self.initial[field] = "" if value is None else str(int(value))

        _apply_css(self)
        self.fields["specifications"].widget.attrs["rows"] = 5
        if self.instance.pk and self.instance.has_posted_movements():
            self.fields["tracking_mode"].disabled = True
            self.fields["tracking_mode"].help_text = (
                "این کالا گردش قطعی دارد؛ بنابراین حالت رهگیری دیگر قابل تغییر نیست. "
                "اگر لازم است حالت تغییر کند، کالای جدیدی با کد داخلی تازه بسازید."
            )

    def clean_internal_code(self):
        code = (self.cleaned_data["internal_code"] or "").strip()
        if not code:
            raise ValidationError("کد فنی الزامی است.")
        queryset = Item.objects.filter(internal_code__iexact=code)
        if self.instance.pk:
            queryset = queryset.exclude(pk=self.instance.pk)
        if queryset.exists():
            raise ValidationError("کالای دیگری با همین کد فنی ثبت شده است.")
        if GoodsRequest.objects.filter(pending_item_data__internal_code__iexact=code).exclude(
            status=RequestStatus.REJECTED,
        ).exclude(pk=self.pending_purchase_request_id).exists():
            raise ValidationError("این کد فنی به یک خرید در جریان اختصاص دارد.")
        return code

    def clean(self):
        cleaned = super().clean()
        if not cleaned.get("condition"):
            cleaned["condition"] = ItemCondition.NEW
        loan_source = (cleaned.get("loan_source") or "").strip()
        if cleaned.get("is_loan"):
            if not loan_source:
                self.add_error("loan_source", "اگر کالا امانتی است، منبع امانت را وارد کنید.")
            else:
                cleaned["loan_source"] = loan_source
        else:
            cleaned["loan_source"] = ""
        if cleaned.get("project_related") is False:
            cleaned["project"] = None
        elif cleaned.get("project_related") and not cleaned.get("project"):
            self.add_error("project", "پروژه را انتخاب کنید.")
        mode = cleaned.get("tracking_mode")
        unit = cleaned.get("unit")
        if mode == TrackingMode.SERIAL and unit and unit != UnitOfMeasure.PIECE:
            self.add_error(
                "unit",
                "برای کالای رهگیری تک‌قطعه‌ای، واحد شمارش باید «عدد» باشد.",
            )
        if (
            self.instance.pk
            and mode
            and mode != self.instance.tracking_mode
            and self.instance.has_posted_movements()
        ):
            self.add_error(
                "tracking_mode",
                "پس از اولین گردش قطعی، تغییر حالت رهگیری مجاز نیست.",
            )
        if cleaned.get("item_class") == ItemClass.SPECIALIZED and not (cleaned.get("specifications") or "").strip():
            self.add_error(
                "specifications",
                "برای کالای تخصصی، نوشتن مشخصات کامل کالا الزامی است.",
            )
        return cleaned


class CategoryForm(forms.ModelForm):
    class Meta:
        model = Category
        fields = ("name", "parent", "is_active")
        labels = {"name": "نام دسته", "is_active": "فعال"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _apply_css(self)

        self.fields["parent"].empty_label = "بدون والد (دستهٔ اصلی)"
        categories = list(Category.objects.values("id", "parent_id", "name"))
        excluded = {self.instance.pk} if self.instance.pk else set()
        children = {}
        for category in categories:
            children.setdefault(category["parent_id"], []).append(category["id"])
        pending = list(excluded)
        while pending:
            for child in children.get(pending.pop(), ()):
                if child not in excluded:
                    excluded.add(child)
                    pending.append(child)
        self.category_tree = [category for category in categories if category["id"] not in excluded]
        self.fields["parent"].queryset = Category.objects.exclude(pk__in=excluded)

    def clean_name(self):
        name = (self.cleaned_data.get("name") or "").strip()
        if not name:
            raise ValidationError("نام دسته الزامی است.")
        duplicate = Category.objects.filter(name__iexact=name)
        if self.instance.pk:
            duplicate = duplicate.exclude(pk=self.instance.pk)
        if duplicate.exists():
            raise ValidationError("دسته‌ای با همین نام ثبت شده است.")
        return name


class UnitForm(forms.ModelForm):
    class Meta:
        model = Unit
        fields = ("name", "is_active", "allow_decimal")
        labels = {"name": "نام واحد", "is_active": "فعال", "allow_decimal": "اجازهٔ مقدار اعشاری"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _apply_css(self)

    def clean_name(self):
        name = (self.cleaned_data.get("name") or "").strip()
        if not name:
            raise ValidationError("نام واحد الزامی است.")
        duplicate = Unit.objects.filter(name__iexact=name)
        if self.instance.pk:
            duplicate = duplicate.exclude(pk=self.instance.pk)
        if duplicate.exists():
            raise ValidationError("واحدی با همین نام ثبت شده است.")
        return name


class DocumentHeaderForm(forms.ModelForm):
    date = JalaliDateField(label="تاریخ سند")

    class Meta:
        model = Document
        fields = [
            "date",
            "paper_number",
            "note",
            "recipient_name",
            "issue_reason",
            "adjustment_reason",
            "related_document",
        ]
        labels = {
            "paper_number": "شماره برگه کاغذی (اختیاری)",
            "note": "توضیحات",
            "recipient_name": "نام تحویل‌گیرنده",
            "issue_reason": "علت خروج",
            "adjustment_reason": "علت اصلاح",
            "related_document": "ارجاع به سند قبلی (اختیاری)",
        }

    def __init__(self, *args, doc_type=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.doc_type = doc_type or getattr(self.instance, "doc_type", None)
        _apply_css(self)
        self.fields["date"].initial = self.fields["date"].initial or format_jalali(
            _dt.date.today()
        )
        queryset = Document.objects.filter(status=DocumentStatus.POSTED).order_by("-date", "-id")
        if self.instance.pk:
            queryset = queryset.exclude(pk=self.instance.pk)
        self.fields["related_document"].queryset = queryset
        self.fields["related_document"].empty_label = "— بدون ارجاع —"

        if self.doc_type == DocumentType.ISSUE:
            self.fields["recipient_name"].required = True
            self.fields["issue_reason"].required = True
            del self.fields["adjustment_reason"]
            del self.fields["related_document"]
            self.fields["note"].widget.attrs.update({"rows": 2})
        elif self.doc_type == DocumentType.ADJUSTMENT:
            self.fields["adjustment_reason"].required = True
            del self.fields["recipient_name"]
            del self.fields["issue_reason"]
        elif self.doc_type == DocumentType.OPENING:
            del self.fields["recipient_name"]
            del self.fields["issue_reason"]
            del self.fields["adjustment_reason"]
            del self.fields["related_document"]
        else:
            del self.fields["recipient_name"]
            del self.fields["issue_reason"]
            del self.fields["adjustment_reason"]
            del self.fields["related_document"]

    def clean_date(self):
        value = self.cleaned_data.get("date")
        if value is None:
            raise ValidationError("تاریخ سند الزامی است.")
        return value


class DocumentLineForm(forms.ModelForm):
    """قلم سند با پشتیبانی قطعه‌های رهگیری‌شده."""

    serials_json = forms.CharField(required=False, widget=forms.HiddenInput)
    units_json = forms.CharField(required=False, widget=forms.HiddenInput)

    class Meta:
        model = DocumentLine
        fields = ["item", "quantity", "direction", "note"]
        labels = {"item": "کالا", "quantity": "مقدار", "direction": "جهت", "note": "توضیح"}

    def __init__(self, *args, doc_type=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.doc_type = doc_type
        self.parsed_serials: list[str] = []
        self.parsed_unit_ids: list[int] = []
        self.fields["item"].queryset = Item.objects.filter(is_active=True).order_by("name")
        self.fields["item"].empty_label = "— انتخاب کالا —"
        _apply_css(self)
        self.fields["quantity"].widget.attrs.update(
            {"step": "0.001", "min": "0", "inputmode": "decimal", "class": "form-input qty-input"}
        )
        self.fields["note"].widget.attrs["placeholder"] = "اختیاری"

        if self.doc_type == DocumentType.ISSUE:
            self.fields["direction"].initial = LineDirection.OUT
            self.fields["direction"].widget = forms.HiddenInput()
        elif self.doc_type == DocumentType.ADJUSTMENT:
            self.fields["direction"].choices = [
                (LineDirection.IN, "افزایش موجودی"),
                (LineDirection.OUT, "کاهش موجودی"),
            ]
        else:
            self.fields["direction"].initial = LineDirection.IN
            self.fields["direction"].widget = forms.HiddenInput()

        if self.instance.pk:
            entries = list(self.instance.unit_entries.all())
            if self.instance.item.is_serial_tracked:
                if self.doc_type == DocumentType.ISSUE or (
                    self.instance.direction == LineDirection.OUT
                ):
                    self.initial["units_json"] = json.dumps(
                        [entry.unit_id for entry in entries if entry.unit_id]
                    )
                else:
                    self.initial["serials_json"] = json.dumps(
                        [entry.serial_number for entry in entries]
                    )

    # ------------------------------------------------------------------
    def _parse_json_list(self, raw, field_name):
        if not raw:
            return []
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            raise ValidationError("داده‌های قطعه‌ها خوانده نشد؛ صفحه را بازخوانی کنید.")
        if not isinstance(parsed, list):
            raise ValidationError("داده‌های قطعه‌ها معتبر نیست.")
        return parsed

    def clean(self):
        cleaned = super().clean()
        item: Item | None = cleaned.get("item")
        direction = cleaned.get("direction") or LineDirection.IN

        if not item:
            return cleaned

        if self.doc_type == DocumentType.ISSUE:
            direction = LineDirection.OUT
            cleaned["direction"] = direction

        is_outgoing = direction == LineDirection.OUT and self.doc_type in (
            DocumentType.ISSUE,
            DocumentType.ADJUSTMENT,
        )

        if item.is_serial_tracked:
            if is_outgoing:
                raw_ids = self._parse_json_list(cleaned.get("units_json"), "units_json")
                try:
                    unit_ids = [int(value) for value in raw_ids]
                except (TypeError, ValueError):
                    self.add_error("item", "شناسه قطعه انتخاب‌شده معتبر نیست.")
                    return cleaned
                if not unit_ids:
                    self.add_error(
                        "quantity",
                        f"برای کالای «{item.name}» باید قطعه‌های موجود را انتخاب کنید.",
                    )
                    return cleaned
                if len(set(unit_ids)) != len(unit_ids):
                    self.add_error("quantity", "یک قطعه دوبار انتخاب شده است.")
                    return cleaned
                valid_ids = set(
                    ItemUnit.objects.filter(
                        pk__in=unit_ids,
                        item=item,
                        status=ItemUnitStatus.IN_STOCK,
                    ).values_list("pk", flat=True)
                )
                if valid_ids != set(unit_ids):
                    missing = sorted(set(unit_ids) - valid_ids)
                    self.add_error(
                        "quantity",
                        "این قطعه‌ها برای خروج در دسترس نیستند: "
                        + "، ".join(str(value) for value in missing),
                    )
                    return cleaned
                self.parsed_unit_ids = unit_ids
                cleaned["quantity"] = Decimal(len(unit_ids))
            else:
                serials = [
                    str(value).strip()
                    for value in self._parse_json_list(cleaned.get("serials_json"), "serials_json")
                ]
                if not serials:
                    self.add_error(
                        "quantity",
                        f"برای کالای «{item.name}» تعداد قطعه‌های ورودی را مشخص کنید.",
                    )
                    return cleaned
                cleaned_serials = [value for value in serials if value]
                if len(set(cleaned_serials)) != len(cleaned_serials):
                    self.add_error("item", "شماره سریال تکراری در یک ردیف وارد شده است.")
                    return cleaned
                # یکتا بودن سریال در سطح کالا
                duplicates = set(
                    ItemUnit.objects.filter(
                        item=item, serial_number__in=cleaned_serials
                    ).values_list("serial_number", flat=True)
                )
                existing_elsewhere = set()
                if self.instance.pk:
                    existing_elsewhere = set(
                        self.instance.unit_entries.filter(
                            serial_number__in=duplicates
                        ).values_list("serial_number", flat=True)
                    )
                remaining = duplicates - existing_elsewhere
                if remaining:
                    self.add_error(
                        "item",
                        "این شماره سریال‌ها قبلاً برای همین کالا ثبت شده‌اند: "
                        + "، ".join(sorted(remaining)),
                    )
                    return cleaned
                self.parsed_serials = serials
                cleaned["quantity"] = Decimal(len(serials))
            cleaned["serials_json"] = cleaned.get("serials_json", "")
            cleaned["units_json"] = cleaned.get("units_json", "")
            return cleaned

        # کالای تعدادی
        quantity = cleaned.get("quantity")
        if quantity is None or quantity <= 0:
            self.add_error("quantity", "مقدار باید بزرگ‌تر از صفر باشد.")
        elif not unit_allows_decimal(code=item.unit) and quantity != quantity.to_integral_value():
            self.add_error(
                "quantity",
                f"مقدار برای واحد «{item.get_unit_display()}» باید عدد صحیح باشد.",
            )
        return cleaned

    def has_unit_data(self) -> bool:
        return bool(self.parsed_serials or self.parsed_unit_ids)

    def save_unit_entries(self, line: DocumentLine) -> None:
        """جایگزینی قطعه‌های قلم بر اساس داده معتبرشده."""
        if not line.item.is_serial_tracked:
            line.unit_entries.all().delete()
            return
        line.unit_entries.all().delete()
        if self.parsed_unit_ids:
            DocumentLineUnit.objects.bulk_create(
                [
                    DocumentLineUnit(line=line, position=position, unit_id=unit_id)
                    for position, unit_id in enumerate(self.parsed_unit_ids)
                ]
            )
        elif self.parsed_serials:
            DocumentLineUnit.objects.bulk_create(
                [
                    DocumentLineUnit(line=line, position=position, serial_number=serial)
                    for position, serial in enumerate(self.parsed_serials)
                ]
            )


DocumentLineFormSet = inlineformset_factory(
    Document,
    DocumentLine,
    form=DocumentLineForm,
    extra=3,
    can_delete=True,
    min_num=1,
    validate_min=True,
)
