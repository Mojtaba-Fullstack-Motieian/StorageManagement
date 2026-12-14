from django.contrib.auth import views as auth_views
from django.urls import path

from . import signatures, views

app_name = "accounts"

urlpatterns = [
    path("profile/signature/", signatures.profile, name="signature"),
    path(
        "login/",
        auth_views.LoginView.as_view(template_name="accounts/login.html"),
        name="login",
    ),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path(
        "password/change/",
        auth_views.PasswordChangeView.as_view(
            template_name="accounts/password_change.html", success_url="/"
        ),
        name="password_change",
    ),
    path("users/", views.user_list, name="user_list"),
    path("users/new/", views.user_create, name="user_create"),
    path("users/transfer/", views.transfer, name="transfer"),
    path("users/<int:pk>/edit/", views.user_edit, name="user_edit"),
]
