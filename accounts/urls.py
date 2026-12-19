from django.contrib.auth import views as auth_views
from django.urls import path, reverse_lazy

from . import signatures, views
from .forms import VerifiedEmailPasswordResetForm

app_name = "accounts"

urlpatterns = [
    path("profile/", views.my_account, name="my_account"),
    path("profile/verify-email/<str:token>/", views.verify_email, name="verify_email"),
    path("profile/bale/start/", views.bale_link_start, name="bale_link_start"),
    path("profile/bale/verify/", views.bale_link_verify, name="bale_link_verify"),
    path("password/reset/bale/", views.bale_password_reset, name="bale_password_reset"),
    path("password/reset/bale/confirm/", views.bale_password_reset_confirm, name="bale_password_reset_confirm"),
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
    path(
        "password/reset/",
        auth_views.PasswordResetView.as_view(
            template_name="accounts/password_reset_form.html",
            email_template_name="accounts/password_reset_email.txt",
            subject_template_name="accounts/password_reset_subject.txt",
            form_class=VerifiedEmailPasswordResetForm,
            success_url=reverse_lazy("accounts:password_reset_done"),
        ),
        name="password_reset",
    ),
    path(
        "password/reset/done/",
        auth_views.PasswordResetDoneView.as_view(
            template_name="accounts/password_reset_done.html"
        ),
        name="password_reset_done",
    ),
    path(
        "password/reset/<uidb64>/<token>/",
        auth_views.PasswordResetConfirmView.as_view(
            template_name="accounts/password_reset_confirm.html",
            success_url=reverse_lazy("accounts:password_reset_complete"),
        ),
        name="password_reset_confirm",
    ),
    path(
        "password/reset/complete/",
        auth_views.PasswordResetCompleteView.as_view(
            template_name="accounts/password_reset_complete.html"
        ),
        name="password_reset_complete",
    ),
    path("users/", views.user_list, name="user_list"),
    path("users/new/", views.user_create, name="user_create"),
    path("users/transfer/", views.transfer, name="transfer"),
    path("users/<int:pk>/edit/", views.user_edit, name="user_edit"),
]
