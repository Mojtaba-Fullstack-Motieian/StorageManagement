"""مدل داده انبار: کالا، قطعه، سند و دفتر گردش موجودی."""
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils import timezone


class TrackingMode(models.TextChoices):
    BULK = "bulk", "تعدادی (فقط مقدار)"
    SERIAL = "serial", "رهگیری تک‌قطعه‌ای (شناسه برای هر قطعه)"


class ItemClass(models.TextChoices):
    SPECIALIZED = "specialized", "تخصصی"
    GENERAL = "general", "عمومی"


class ItemCondition(models.TextChoices):
    NEW = "new", "نو"
    USED = "used", "دست دوم"


class UnitOfMeasure(models.TextChoices):
    PIECE = "pcs", "عدد"
    METER = "m", "متر"
    KILOGRAM = "kg", "کیلوگرم"
    LITER = "l", "لیتر"
    PACK = "pack", "بسته"
    ROLL = "roll", "رول"
    PAIR = "pair", "جفت"
    SET = "set", "ست"


class DocumentType(models.TextChoices):
    OPENING = "opening", "موجودی افتتاحیه"
    RECEIPT = "receipt", "رسید ورود"
    ISSUE = "issue", "حواله خروج"
    ADJUSTMENT = "adjustment", "اصلاح موجودی"


DOCUMENT_NUMBER_PREFIX = {
    DocumentType.OPENING: "OPN",
    DocumentType.RECEIPT: "REC",
    DocumentType.ISSUE: "ISS",
    DocumentType.ADJUSTMENT: "ADJ",
}


class DocumentStatus(models.TextChoices):
    DRAFT = "draft", "پیش‌نویس"
    POSTED = "posted", "قطعی"


class RequestStatus(models.TextChoices):
    NEW = "new", "در انتظار بررسی انبار"
    ROUTE = "route", "نیازمند تعیین مسیر تأیید"
    SPEC_DRAFT = "spec_draft", "در انتظار ارسال مشخصات توسط انبار"
    SPEC_REVIEW = "spec_review", "در انتظار تأیید مشخصات توسط متقاضی"
    SPEC_REJECTED = "spec_rejected", "مشخصات رد شد؛ در انتظار اقدام انبار"
    SPEC_CONFIRMED = "spec_confirmed", "تأیید متقاضی؛ در انتظار ارسال برای مجوز"
    SPLIT_REVIEW = "split_review", "پیشنهاد تأمین جزئی؛ در انتظار تأیید متقاضی"
    SPLIT_REJECTED = "split_rejected", "پیشنهاد تأمین جزئی رد شد؛ در انتظار اقدام انبار"
    SPLIT_CONFIRMED = "split_confirmed", "تأیید متقاضی؛ در انتظار ارسال برای مجوز"
    PURCHASE_MIDDLE = "purchase_middle", "درخواست خرید در انتظار تأیید مدیر میانی"
    MIDDLE = "middle", "در انتظار تأیید مدیر میانی"
    CEO = "ceo", "در انتظار تأیید مدیرعامل"
    READY = "ready", "آماده تحویل"
    DELIVERED = "delivered", "تحویل شد"
    REJECTED = "rejected", "رد شد"
    PURCHASED = "purchased", "درخواست خرید تأیید شد"


class RequestCase(models.Model):
    requester = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(default=timezone.now)
    explanation = models.TextField("توضیحات کلی درخواست", blank=True)
    project = models.ForeignKey(
        "Project", verbose_name="پروژه", null=True, blank=True,
        on_delete=models.PROTECT, related_name="requests",
    )
    task = models.ForeignKey(
        "Task", verbose_name="تسک", null=True, blank=True,
        on_delete=models.PROTECT, related_name="requests",
    )


class RequestPurpose(models.TextChoices):
    LOAN = "loan", "امانت"
    PROJECT = "project", "پروژه"


class GoodsRequest(models.Model):
    case = models.ForeignKey(RequestCase, null=True, on_delete=models.PROTECT, related_name="lines")
    position = models.PositiveIntegerField(default=1)
    requested_unit = models.CharField("واحد شمارش", max_length=50, blank=True)
    needed_from = models.DateField("نیاز از تاریخ", null=True)
    needed_to = models.DateField("نیاز تا تاریخ", null=True)
    requester = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    description = models.CharField("نام یا شرح کالا", max_length=200)
    purpose = models.CharField("نوع استفاده", max_length=10, choices=RequestPurpose.choices, blank=True, default="")
    requested_quantity = models.DecimalField("مقدار درخواستی", max_digits=14, decimal_places=3)
    explanation = models.TextField("توضیح", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    item = models.ForeignKey("Item", null=True, on_delete=models.PROTECT)
    quantity = models.DecimalField(max_digits=14, decimal_places=3)
    purchase = models.BooleanField(default=False)
    status = models.CharField(max_length=20, choices=RequestStatus.choices, default=RequestStatus.NEW, db_index=True)
    middle = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+")
    ceo = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+")
    policy = models.CharField(max_length=10, blank=True)
    policy_version = models.PositiveIntegerField(default=0)
    revision = models.PositiveIntegerField(default=0)
    spec_text = models.TextField("مشخصات ارسالی انبار به متقاضی", blank=True)
    requester_note = models.TextField("مشخصات مورد نظر متقاضی", blank=True)
    spec_round = models.PositiveIntegerField("دور تبادل مشخصات", default=0)
    available_quantity = models.DecimalField(
        "مقدار قابل تأمین از موجودی", max_digits=14, decimal_places=3, default=Decimal("0")
    )
    shortfall_quantity = models.DecimalField(
        "مقدار ناموجود (پیشنهاد خرید)", max_digits=14, decimal_places=3, default=Decimal("0")
    )
    purchase_receipt_image = models.FileField(
        "تصویر رسید خرید", upload_to="purchase_receipts/%Y/%m/", null=True, blank=True
    )

    class Meta:
        constraints = [models.CheckConstraint(condition=Q(requested_quantity__gt=0, quantity__gt=0), name="positive_goods_request_quantity")]


class AuditEvent(models.Model):
    at = models.DateTimeField(auto_now_add=True, db_index=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+")
    kind = models.CharField(max_length=40, db_index=True)
    record = models.CharField(max_length=50, db_index=True)
    goods_request = models.ForeignKey(GoodsRequest, null=True, on_delete=models.PROTECT)
    details = models.JSONField(default=dict)
    visible = models.BooleanField(default=False)
    signature_png = models.BinaryField(null=True, editable=False)
    signed_name = models.CharField(max_length=255, blank=True)

    @property
    def status_label(self):
        status = self.details.get("after")
        if self.kind == "return_requested":
            return "درخواست مرجوعی ثبت شد"
        if self.kind == "return_approved":
            return "مرجوعی تأیید و به انبار وارد شد"
        return RequestStatus(status).label if status in RequestStatus.values else self.kind

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("رویداد ثبت‌شده قابل تغییر نیست.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("رویداد ثبت‌شده قابل حذف نیست.")


class Notification(models.Model):
    recipient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    event = models.ForeignKey(AuditEvent, on_delete=models.PROTECT)
    acknowledged_at = models.DateTimeField(null=True, blank=True)


class Project(models.Model):
    code = models.CharField("کد پروژه", max_length=50, unique=True)
    name = models.CharField("نام پروژه", max_length=200, unique=True)
    is_active = models.BooleanField("فعال", default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name="ثبت‌کننده", null=True, blank=True,
        on_delete=models.PROTECT, related_name="projects_created",
    )

    class Meta:
        ordering = ["name"]
        verbose_name = "پروژه"
        verbose_name_plural = "پروژه‌ها"

    def __str__(self):
        return f"{self.code} — {self.name}"


class Task(models.Model):
    """تسک تعریف‌شده توسط مدیر میانی برای یک پروژه."""

    project = models.ForeignKey(
        Project, verbose_name="پروژه", on_delete=models.PROTECT, related_name="tasks"
    )
    name = models.CharField("نام تسک", max_length=200)
    is_active = models.BooleanField("فعال", default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name="ثبت‌کننده", null=True, blank=True,
        on_delete=models.PROTECT, related_name="tasks_created",
    )
    created_at = models.DateTimeField("زمان ایجاد", auto_now_add=True)

    class Meta:
        ordering = ["project__name", "name"]
        verbose_name = "تسک"
        verbose_name_plural = "تسک‌ها"
        constraints = [
            models.UniqueConstraint(
                fields=["project", "name"], name="unique_task_name_per_project"
            )
        ]

    def __str__(self):
        return f"{self.project.name} — {self.name}"


class ApprovalPolicy(models.TextChoices):
    NONE = "none", "بدون مجوز"
    MIDDLE = "middle", "فقط مدیر میانی"
    BOTH = "both", "مدیر میانی و سپس مدیرعامل"


class Category(models.Model):
    """دسته‌بندی کالا که انباردار تعریف می‌کند."""

    name = models.CharField("نام دسته", max_length=120, unique=True)
    parent = models.ForeignKey(
        "self", verbose_name="دستهٔ والد", null=True, blank=True,
        related_name="children", on_delete=models.PROTECT,
    )

    def clean(self):
        super().clean()
        if self.pk and self.parent_id:
            parents = dict(Category.objects.values_list("pk", "parent_id"))
            seen = {self.pk}
            ancestor = self.parent_id
            while ancestor:
                if ancestor in seen:
                    raise ValidationError({"parent": "دسته نمی‌تواند زیرمجموعهٔ خودش یا یکی از زیر‌دسته‌هایش باشد."})
                seen.add(ancestor)
                ancestor = parents.get(ancestor)

    is_active = models.BooleanField("فعال", default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="ثبت‌کننده",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="categories_created",
    )
    created_at = models.DateTimeField("زمان ایجاد", auto_now_add=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "دسته‌بندی کالا"
        verbose_name_plural = "دسته‌بندی کالاها"

    def __str__(self) -> str:
        return self.name


class Unit(models.Model):
    """واحد شمارش کالا؛ انباردار آن را تعریف می‌کند و همه‌جا از همین فهرست انتخاب می‌شود."""

    name = models.CharField("نام واحد", max_length=50, unique=True)
    code = models.CharField(
        "کد واحد",
        max_length=30,
        unique=True,
        blank=True,
        editable=False,
        help_text="به‌صورت خودکار توسط سامانه اختصاص می‌یابد.",
    )
    is_active = models.BooleanField("فعال", default=True)
    allow_decimal = models.BooleanField(
        "اجازهٔ مقدار اعشاری",
        default=True,
        help_text="اگر خاموش باشد، مقدار این واحد باید عدد صحیح باشد.",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="ثبت‌کننده",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="units_created",
    )
    created_at = models.DateTimeField("زمان ایجاد", auto_now_add=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "واحد شمارش"
        verbose_name_plural = "واحدهای شمارش"

    def __str__(self) -> str:
        return self.name

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if not self.code:
            self.code = f"u{self.pk}"
            Unit.objects.filter(pk=self.pk).update(code=self.code)


def unit_allows_decimal(*, code=None, name=None) -> bool:
    """آیا واحدِ داده‌شده اجازهٔ مقدار اعشاری می‌دهد؟ واحد نامشخص → True."""
    unit = None
    if code:
        unit = Unit.objects.filter(code=code).first()
    elif name:
        unit = Unit.objects.filter(name=name).first()
    return True if unit is None else unit.allow_decimal


class Item(models.Model):
    """کالای انبار."""

    name = models.CharField("نام کالا", max_length=200)
    category = models.ForeignKey(
        Category,
        verbose_name="دسته‌بندی",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="items",
    )
    item_class = models.CharField(
        "دسته کالا",
        max_length=12,
        choices=ItemClass.choices,
        default=ItemClass.GENERAL,
        help_text="تخصصی: مشخصات کامل کالا پیش از تحویل باید توسط متقاضی تأیید شود.",
    )
    condition = models.CharField(
        "وضعیت کالا (نو/دست دوم)",
        max_length=10,
        choices=ItemCondition.choices,
        default=ItemCondition.NEW,
        help_text="نو یا دست دوم بودن کالا؛ هنگام پاسخ به درخواست برای متقاضی نمایش داده می‌شود.",
    )
    is_loan = models.BooleanField(
        "امانت است؟",
        default=False,
        help_text="اگر کالا امانتی است، منبع امانت هم ثبت می‌شود و برای متقاضی و تأییدکنندگان نمایش داده می‌شود.",
    )
    loan_source = models.CharField(
        "امانت از کجا",
        max_length=200,
        blank=True,
        help_text="نام شخص یا سازمانی که کالا از آن امانت گرفته شده است.",
    )
    consumable = models.BooleanField("مصرفی است؟", null=True, blank=True)
    project_related = models.BooleanField("مرتبط با پروژه است؟", null=True, blank=True)
    project = models.ForeignKey(Project, verbose_name="پروژه", null=True, blank=True, on_delete=models.PROTECT)
    approval_policy = models.CharField("مجوز لازم برای خروج", max_length=10, choices=ApprovalPolicy.choices, null=True, blank=True)
    policy_version = models.PositiveIntegerField(default=0, editable=False)
    internal_code = models.CharField(
        "کد فنی",
        max_length=50,
        unique=True,
        help_text="کد فنی کالا را انباردار وارد می‌کند و باید یکتا باشد.",
    )
    serial_number = models.CharField(
        "سریال کالا",
        max_length=40,
        unique=True,
        null=True,
        blank=True,
        editable=False,
        help_text="به‌صورت خودکار توسط سامانه به هر کالا اختصاص می‌یابد.",
    )
    specifications = models.TextField(
        "مشخصات کامل کالا",
        blank=True,
        help_text="مشخصات دقیق کالا بدون محدودیت طول؛ برای کالای تخصصی الزامی است.",
    )
    manufacturer_model_code = models.CharField(
        "کد مدل سازنده",
        max_length=100,
        blank=True,
        help_text="برای کالای تخصصی الزامی است. مدل محصول را مشخص می‌کند و ممکن است روی چند قطعه یکسان تکرار شود.",
    )
    location = models.CharField(
        "مکان کالا",
        max_length=200,
        blank=True,
        help_text="مکان نگهداری کالا در انبار؛ متن فارسی یا انگلیسی، با یا بدون عدد.",
    )
    unit = models.CharField(
        "واحد شمارش", max_length=30, default=UnitOfMeasure.PIECE
    )
    min_stock = models.DecimalField(
        "حداقل موجودی", max_digits=14, decimal_places=3, default=Decimal("0"), editable=False
    )
    tracking_mode = models.CharField(
        "حالت رهگیری",
        max_length=10,
        choices=TrackingMode.choices,
        default=TrackingMode.BULK,
    )
    is_active = models.BooleanField("فعال", default=True)
    note = models.TextField("توضیحات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="ثبت‌کننده",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="items_created",
    )
    created_at = models.DateTimeField("زمان ایجاد", auto_now_add=True)
    updated_at = models.DateTimeField("زمان ویرایش", auto_now=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "کالا"
        verbose_name_plural = "کالاها"
        constraints = [
            models.CheckConstraint(
                condition=Q(min_stock__gte=0), name="item_min_stock_non_negative"
            )
        ]

    def __str__(self) -> str:
        return f"{self.name} ({self.internal_code})"

    def get_unit_display(self) -> str:
        if not self.unit:
            return ""
        name = Unit.objects.filter(code=self.unit).values_list("name", flat=True).first()
        return name or self.unit

    @property
    def is_serial_tracked(self) -> bool:
        return self.tracking_mode == TrackingMode.SERIAL

    @property
    def stock(self) -> Decimal:
        balance = getattr(self, "balance", None)
        return balance.quantity if balance else Decimal("0")

    def has_posted_movements(self) -> bool:
        return DocumentLine.objects.filter(
            item=self, document__status=DocumentStatus.POSTED
        ).exists()

    def clean(self):
        self.name = (self.name or "").strip()
        if bool(self.project_id) != bool(self.project_related):
            raise ValidationError({"project": "برای کالای مرتبط انتخاب پروژه الزامی است."})
        self.internal_code = (self.internal_code or "").strip()
        self.manufacturer_model_code = (self.manufacturer_model_code or "").strip()
        if self.item_class == ItemClass.SPECIALIZED and not self.manufacturer_model_code:
            raise ValidationError({"manufacturer_model_code": "برای کالای تخصصی، کد مدل سازنده الزامی است."})
        if not self.name:
            raise ValidationError({"name": "نام کالا الزامی است."})
        if not self.internal_code:
            raise ValidationError({"internal_code": "کد داخلی الزامی است."})
        if self.is_serial_tracked and self.unit != UnitOfMeasure.PIECE:
            raise ValidationError(
                {
                    "tracking_mode": "برای کالای رهگیری تک‌قطعه‌ای، واحد شمارش باید «عدد» باشد."
                }
            )
    def save(self, *args, **kwargs):
        if self.pk:
            previous = (
                Item.objects.filter(pk=self.pk).values_list("tracking_mode", flat=True).first()
            )
            if (
                previous
                and previous != self.tracking_mode
                and self.has_posted_movements()
            ):
                raise ValidationError(
                    {
                        "tracking_mode": (
                            "پس از ثبت اولین گردش قطعی، تغییر حالت رهگیری مجاز نیست؛ "
                            "چون شناسه‌های ساخته‌شده برای قطعه‌ها و اسناد ثبت‌شده "
                            "دیگر با حالت جدید سازگار نیستند."
                        )
                    }
                )
        self.full_clean(exclude=["created_by"], validate_unique=False)
        super().save(*args, **kwargs)
        if not self.serial_number:
            self.serial_number = f"ITM-{self.pk:06d}"
            Item.objects.filter(pk=self.pk).update(serial_number=self.serial_number)


class ItemImage(models.Model):
    """تصویر کالا؛ فقط انباردار ثبت می‌کند و انباردار و مدیرعامل می‌بینند."""

    item = models.ForeignKey(
        Item, verbose_name="کالا", on_delete=models.CASCADE, related_name="images"
    )
    image = models.FileField("فایل تصویر", upload_to="item_images/%Y/%m/")
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="بارگذاری‌کننده",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    created_at = models.DateTimeField("زمان بارگذاری", auto_now_add=True)

    class Meta:
        verbose_name = "تصویر کالا"
        verbose_name_plural = "تصاویر کالا"
        ordering = ("-created_at", "-pk")

    def __str__(self) -> str:
        return f"تصویر {self.pk} — {self.item.name}"


class ItemBalance(models.Model):
    """موجودی جاری هر کالا؛ فقط از طریق سند قطعی تغییر می‌کند."""

    item = models.OneToOneField(
        Item, verbose_name="کالا", on_delete=models.CASCADE, related_name="balance"
    )
    quantity = models.DecimalField(
        "موجودی", max_digits=16, decimal_places=3, default=Decimal("0")
    )
    updated_at = models.DateTimeField("زمان به‌روزرسانی", auto_now=True)

    class Meta:
        verbose_name = "موجودی کالا"
        verbose_name_plural = "موجودی کالاها"
        constraints = [
            models.CheckConstraint(
                condition=Q(quantity__gte=0), name="item_balance_non_negative"
            )
        ]

    def __str__(self) -> str:
        return f"{self.item.name}: {self.quantity}"


class ItemUnitStatus(models.TextChoices):
    IN_STOCK = "in_stock", "موجود"
    ISSUED = "issued", "خارج‌شده"


class ItemUnit(models.Model):
    """یک قطعه فیزیکی از کالای رهگیری‌شده."""

    item = models.ForeignKey(
        Item, verbose_name="کالا", on_delete=models.PROTECT, related_name="units"
    )
    internal_id = models.CharField("شناسه داخلی قطعه", max_length=40, unique=True)
    serial_number = models.CharField(
        "شماره سریال کارخانه", max_length=100, blank=True, db_index=True
    )
    status = models.CharField(
        "وضعیت",
        max_length=10,
        choices=ItemUnitStatus.choices,
        default=ItemUnitStatus.IN_STOCK,
        db_index=True,
    )
    received_document = models.ForeignKey(
        "Document",
        verbose_name="سند ورود",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="units_received",
    )
    received_at = models.DateTimeField("زمان ورود", null=True, blank=True)
    issued_document = models.ForeignKey(
        "Document",
        verbose_name="سند خروج",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="units_issued",
    )
    issued_at = models.DateTimeField("زمان خروج", null=True, blank=True)
    note = models.CharField("توضیحات", max_length=200, blank=True)

    class Meta:
        ordering = ["internal_id"]
        verbose_name = "قطعه"
        verbose_name_plural = "قطعه‌ها"
        constraints = [
            models.UniqueConstraint(
                fields=["item", "serial_number"],
                condition=~Q(serial_number=""),
                name="unique_serial_per_item",
            )
        ]

    def __str__(self) -> str:
        if self.serial_number:
            return f"{self.internal_id} / سریال {self.serial_number}"
        return self.internal_id

    @property
    def status_label(self) -> str:
        return self.get_status_display()


class Document(models.Model):
    """سند انبار (افتتاحیه، ورود، خروج، اصلاح)."""

    doc_type = models.CharField("نوع سند", max_length=20, choices=DocumentType.choices)
    goods_request = models.OneToOneField("GoodsRequest", null=True, blank=True, on_delete=models.PROTECT)
    number = models.CharField("شماره داخلی سند", max_length=30, unique=True)
    date = models.DateField("تاریخ سند")
    paper_number = models.CharField(
        "شماره برگه کاغذی", max_length=50, blank=True
    )
    status = models.CharField(
        "وضعیت",
        max_length=10,
        choices=DocumentStatus.choices,
        default=DocumentStatus.DRAFT,
        db_index=True,
    )
    note = models.TextField("توضیحات", blank=True)

    recipient_name = models.CharField("نام تحویل‌گیرنده", max_length=150, blank=True)
    issue_reason = models.CharField("علت خروج", max_length=200, blank=True)

    adjustment_reason = models.CharField("علت اصلاح", max_length=200, blank=True)
    related_document = models.ForeignKey(
        "self",
        verbose_name="سند مرتبط",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="related_documents",
        help_text="اختیاری؛ می‌توانید سندی که این اصلاح به آن ارجاع دارد را انتخاب کنید.",
    )

    submission_token = models.CharField(
        "نشانه ارسال فرم", max_length=64, unique=True, editable=False
    )

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="ثبت‌کننده",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="documents_created",
    )
    created_at = models.DateTimeField("زمان ایجاد", auto_now_add=True)
    updated_at = models.DateTimeField("زمان ویرایش", auto_now=True)
    posted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="ثبت قطعی‌کننده",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="documents_posted",
    )
    posted_at = models.DateTimeField("زمان ثبت قطعی", null=True, blank=True)

    class Meta:
        ordering = ["-date", "-id"]
        verbose_name = "سند انبار"
        verbose_name_plural = "اسناد انبار"
        permissions = [
            ("post_opening_document", "ثبت قطعی موجودی افتتاحیه"),
            ("post_adjustment_document", "ثبت قطعی اصلاح موجودی"),
        ]

    def __str__(self) -> str:
        return f"{self.number} - {self.get_doc_type_display()}"

    @property
    def is_draft(self) -> bool:
        return self.status == DocumentStatus.DRAFT

    @property
    def is_posted(self) -> bool:
        return self.status == DocumentStatus.POSTED

    @property
    def status_label(self) -> str:
        return self.get_status_display()

    @property
    def requires_manager_to_post(self) -> bool:
        return self.doc_type in (DocumentType.OPENING, DocumentType.ADJUSTMENT)

    def total_lines(self) -> int:
        return self.lines.count()

    def clean(self):
        if self.doc_type == DocumentType.ISSUE:
            if not (self.recipient_name or "").strip():
                raise ValidationError({"recipient_name": "نام تحویل‌گیرنده الزامی است."})
            if not (self.issue_reason or "").strip():
                raise ValidationError({"issue_reason": "علت خروج الزامی است."})
        if self.doc_type == DocumentType.ADJUSTMENT and not (self.adjustment_reason or "").strip():
            raise ValidationError({"adjustment_reason": "علت اصلاح موجودی الزامی است."})
        if self.related_document_id and self.related_document_id == self.pk:
            raise ValidationError({"related_document": "ارجاع سند به خودش مجاز نیست."})

    def save(self, *args, **kwargs):
        allow_posted_write = getattr(self, "_allow_posted_write", False)
        if self.pk and not allow_posted_write:
            previous = (
                Document.objects.filter(pk=self.pk)
                .values_list("status", flat=True)
                .first()
            )
            if previous == DocumentStatus.POSTED:
                raise ValidationError(
                    "سند قطعی قابل ویرایش نیست. برای اصلاح، سند «اصلاح موجودی» جدید ثبت کنید."
                )
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        current_status = self.status
        if self.pk:
            current_status = (
                Document.objects.filter(pk=self.pk)
                .values_list("status", flat=True)
                .first()
                or current_status
            )
        if current_status == DocumentStatus.POSTED:
            raise ValidationError("سند قطعی قابل حذف نیست.")
        return super().delete(*args, **kwargs)


class LineDirection(models.TextChoices):
    IN = "in", "افزایش"
    OUT = "out", "کاهش"


class DocumentLine(models.Model):
    """یک قلم سند انبار."""

    document = models.ForeignKey(
        Document, verbose_name="سند", on_delete=models.CASCADE, related_name="lines"
    )
    item = models.ForeignKey(
        Item, verbose_name="کالا", on_delete=models.PROTECT, related_name="document_lines"
    )
    quantity = models.DecimalField(
        "مقدار",
        max_digits=16,
        decimal_places=3,
        default=Decimal("0"),
        help_text="برای کالای رهگیری‌شده، مقدار از تعداد قطعه‌های انتخاب‌شده محاسبه می‌شود.",
    )
    direction = models.CharField(
        "جهت",
        max_length=3,
        choices=LineDirection.choices,
        default=LineDirection.IN,
        help_text="فقط در سند اصلاح موجودی استفاده می‌شود.",
    )
    note = models.CharField("توضیح قلم", max_length=200, blank=True)
    position = models.PositiveIntegerField("ردیف", default=0)

    class Meta:
        ordering = ["position", "id"]
        verbose_name = "قلم سند"
        verbose_name_plural = "اقلام سند"

    def __str__(self) -> str:
        return f"{self.item.name} × {self.effective_quantity()} {self.item.get_unit_display()}"

    @property
    def unit_rows(self):
        return self.unit_entries.all()

    def effective_quantity(self) -> Decimal:
        """مقدار نهایی قلم؛ برای کالای تک‌قطعه‌ای از تعداد قطعه‌ها."""
        if self.item.is_serial_tracked:
            return Decimal(self.unit_entries.count())
        return self.quantity or Decimal("0")

    def signed_quantity(self) -> Decimal:
        """اثر قلم بر موجودی (مثبت یا منفی)."""
        quantity = self.effective_quantity()
        doc_type = self.document.doc_type
        if doc_type == DocumentType.ISSUE:
            return -quantity
        if doc_type == DocumentType.ADJUSTMENT:
            return -quantity if self.direction == LineDirection.OUT else quantity
        return quantity


class DocumentLineUnit(models.Model):
    """قطعه متصل به قلم سند (برای کالاهای رهگیری‌شده)."""

    line = models.ForeignKey(
        DocumentLine, verbose_name="قلم سند", on_delete=models.CASCADE, related_name="unit_entries"
    )
    position = models.PositiveIntegerField("ردیف", default=0)
    unit = models.ForeignKey(
        ItemUnit,
        verbose_name="قطعه",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="line_entries",
        help_text="برای ورود، پس از ثبت قطعی پر می‌شود.",
    )
    serial_number = models.CharField("شماره سریال کارخانه", max_length=100, blank=True)
    note = models.CharField("توضیح", max_length=200, blank=True)

    class Meta:
        ordering = ["position", "id"]
        verbose_name = "قطعه قلم سند"
        verbose_name_plural = "قطعه‌های اقلام سند"

    def __str__(self) -> str:
        return self.serial_number or f"قطعه #{self.position + 1}"


class GoodsReturn(models.Model):
    goods_request = models.ForeignKey(GoodsRequest, on_delete=models.PROTECT, related_name="returns")
    quantity = models.DecimalField("مقدار مرجوعی", max_digits=14, decimal_places=3)
    reason = models.TextField("دلیل مرجوعی", blank=True)
    units = models.ManyToManyField(ItemUnit, blank=True, related_name="goods_returns")
    created_at = models.DateTimeField(auto_now_add=True)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="approved_returns")
    approved_at = models.DateTimeField(null=True, blank=True)
    document = models.OneToOneField(Document, null=True, blank=True, on_delete=models.PROTECT, related_name="goods_return")

    class Meta:
        constraints = [models.CheckConstraint(condition=Q(quantity__gt=0), name="positive_goods_return_quantity")]


class StockLedgerEntry(models.Model):
    """دفتر گردش موجودی؛ فقط با سند قطعی ثبت می‌شود و تغییرناپذیر است."""

    item = models.ForeignKey(
        Item, verbose_name="کالا", on_delete=models.PROTECT, related_name="ledger_entries"
    )
    document = models.ForeignKey(
        Document, verbose_name="سند", on_delete=models.PROTECT, related_name="ledger_entries"
    )
    line = models.ForeignKey(
        DocumentLine,
        verbose_name="قلم سند",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="ledger_entries",
    )
    unit = models.ForeignKey(
        ItemUnit,
        verbose_name="قطعه",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="ledger_entries",
    )
    quantity_delta = models.DecimalField("تغییر موجودی", max_digits=16, decimal_places=3)
    balance_after = models.DecimalField("موجودی پس از ثبت", max_digits=16, decimal_places=3)
    created_at = models.DateTimeField("زمان ثبت", auto_now_add=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="ثبت‌کننده",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="ledger_entries",
    )

    class Meta:
        ordering = ["-id"]
        verbose_name = "گردش موجودی"
        verbose_name_plural = "گردش‌های موجودی"
        indexes = [
            models.Index(fields=["item", "-id"], name="ledger_item_id_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.item.name}: {self.quantity_delta:+}"

    def delete(self, *args, **kwargs):
        raise ValidationError("ردیف گردش موجودی قابل حذف نیست.")


class DocumentSequence(models.Model):
    """شمارنده شماره داخلی اسناد به تفکیک نوع."""

    doc_type = models.CharField("نوع سند", max_length=20, choices=DocumentType.choices, unique=True)
    last_number = models.PositiveIntegerField("آخرین شماره", default=0)

    class Meta:
        verbose_name = "شمارنده اسناد"
        verbose_name_plural = "شمارنده‌های اسناد"

    def __str__(self) -> str:
        return f"{self.get_doc_type_display()}: {self.last_number}"
