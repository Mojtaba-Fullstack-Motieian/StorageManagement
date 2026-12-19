"""کاربران سامانه و نقش‌های دسترسی."""
from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q


class Role(models.TextChoices):
    MANAGER = "manager", "مدیر (نیازمند تعیین نقش)"
    STOREKEEPER = "storekeeper", "انباردار"
    VIEWER = "viewer", "مشاهده‌گر (نیازمند تعیین نقش)"
    EMPLOYEE = "employee", "کاربر عادی"
    MIDDLE = "middle", "مدیر میانی"
    CEO = "ceo", "مدیرعامل"
    FINANCE = "finance", "مدیر مالی"


class User(AbstractUser):
    """کاربر سامانه با یک نقش ثابت."""

    role = models.CharField(
        "نقش", max_length=20, choices=Role.choices, default=Role.VIEWER
    )
    phone = models.CharField("تلفن", max_length=20, blank=True)
    email_verified = models.BooleanField("تایید ایمیل", default=False)
    bale_chat_id = models.CharField("شناسه بله", max_length=64, blank=True)
    bale_verified = models.BooleanField("تایید بله", default=False)
    signature_png = models.BinaryField(null=True, editable=False)
    supervisor = models.ForeignKey(
        "self", on_delete=models.PROTECT, null=True, blank=True, related_name="subordinates"
    )

    class Meta:
        verbose_name = "کاربر"
        verbose_name_plural = "کاربران"
        constraints = [
            models.UniqueConstraint(
                fields=["role"],
                condition=Q(role="ceo", is_active=True),
                name="unique_active_ceo",
            )
        ]

    def clean(self):
        super().clean()
        if self.pk and not self.is_active and User.objects.filter(pk=self.pk, is_active=True).exists():
            from inventory.clearance import deactivation_error
            message = deactivation_error(self)
            if message:
                raise ValidationError(message)
        if self.role == Role.CEO and self.is_active:
            qs = User.objects.filter(role=Role.CEO, is_active=True)
            if self.pk:
                qs = qs.exclude(pk=self.pk)
            if qs.exists():
                raise ValidationError(
                    {"role": "در سامانه فقط یک مدیرعامل فعال می‌تواند وجود داشته باشد."}
                )

    def __str__(self) -> str:
        return self.display_name

    @property
    def display_name(self) -> str:
        return self.get_full_name() or self.username

    @property
    def role_label(self) -> str:
        return self.get_role_display()

    # --- مجوزهای دامنه‌ای (کنترل سمت سرور) ---------------------------------
    @property
    def is_manager_role(self) -> bool:
        return self.role == Role.CEO

    @property
    def can_post_inout(self) -> bool:
        """ثبت قطعی رسید ورود و حواله خروج."""
        return self.is_active and self.role == Role.STOREKEEPER

    @property
    def can_post_admin_documents(self) -> bool:
        """ثبت قطعی موجودی افتتاحیه و اصلاح موجودی: فقط مدیر."""
        return self.can_post_inout

    @property
    def can_manage_users(self) -> bool:
        return self.role in (Role.CEO, Role.MIDDLE)

    @property
    def is_viewer_only(self) -> bool:
        return not self.can_post_inout
