"""فرم‌های مدیریت کاربران."""
from django import forms
from django.contrib.auth.forms import UserCreationForm

from .models import Role, User


class UserForm(forms.ModelForm):
    password = forms.CharField(
        label="گذرواژه",
        required=False,
        widget=forms.PasswordInput(render_value=False),
        help_text="برای کاربر جدید الزامی است؛ در ویرایش فقط در صورت تغییر پر کنید.",
    )

    class Meta:
        model = User
        fields = ["username", "first_name", "last_name", "email", "phone", "is_active"]
        labels = {
            "username": "نام کاربری",
            "first_name": "نام",
            "last_name": "نام خانوادگی",
            "email": "رایانامه",
            "is_active": "فعال",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            css = "form-input"
            if isinstance(field.widget, (forms.Select,)):
                css = "form-select"
            if isinstance(field.widget, forms.CheckboxInput):
                css = "form-check"
            field.widget.attrs.setdefault("class", css)
        if self.instance.pk is None:
            self.fields["password"].required = True

    def clean_username(self):
        username = self.cleaned_data["username"].strip()
        qs = User.objects.filter(username__iexact=username)
        if self.instance.pk:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise forms.ValidationError("این نام کاربری قبلاً ثبت شده است.")
        return username

    def save(self, commit=True):
        user = super().save(commit=False)
        password = self.cleaned_data.get("password")
        if password:
            user.set_password(password)
        if commit:
            user.save()
        return user
