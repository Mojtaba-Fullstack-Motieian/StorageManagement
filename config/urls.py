"""نقشه آدرس‌های پروژه."""
from django.contrib.auth import views as auth_views
from django.urls import include, path

urlpatterns = [
    path("", include("inventory.urls")),
    path("", include("accounts.urls")),
]
