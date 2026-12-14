"""آدرس‌های بخش انبار."""
from django.urls import path

from . import request_views, views

app_name = "inventory"

urlpatterns = [
    path("requests/notifications/", request_views.notifications, name="notifications"),
    path("requests/new/", request_views.create, name="request_create"),
    path("requests/mine/", request_views.queue, {"mode": "mine"}, name="requests_mine"),
    path("requests/inbox/", request_views.queue, {"mode": "new"}, name="requests_new"),
    path("requests/ready/", request_views.queue, {"mode": "ready"}, name="requests_ready"),
    path("requests/approvals/", request_views.queue, {"mode": "approvals"}, name="requests_approvals"),
    path("requests/<int:pk>/", request_views.case_detail, name="request_detail"),
    path("requests/<int:pk>/print/", request_views.print_case, name="request_print"),
    path("request-lines/<int:pk>/", request_views.detail, name="request_line"),
    path("projects/", request_views.projects, name="projects"),
    path("projects/<int:pk>/", request_views.projects, name="project_edit"),
    path("tasks/", request_views.tasks, name="tasks"),
    path("tasks/<int:pk>/", request_views.tasks, name="task_edit"),
    path("reports/events/", request_views.events, name="events"),
    path("", views.dashboard, name="dashboard"),
    path("items/", views.item_list, name="item_list"),
    path("items/new/", views.item_create, name="item_create"),
    path("items/<int:pk>/", views.item_detail, name="item_detail"),
    path("items/<int:pk>/edit/", views.item_edit, name="item_edit"),
    path("items/<int:pk>/units.json", views.item_units_api, name="item_units_api"),
    path("documents/", views.document_list, name="document_list"),
    path("documents/new/<slug:doc_type_slug>/", views.document_create, name="document_create"),
    path("documents/<int:pk>/", views.document_detail, name="document_detail"),
    path("documents/<int:pk>/edit/", views.document_edit, name="document_edit"),
    path("documents/<int:pk>/confirm/", views.document_confirm, name="document_confirm"),
    path("documents/<int:pk>/post/", views.document_post, name="document_post"),
    path("documents/<int:pk>/delete/", views.document_delete, name="document_delete"),
    path("reports/stock/", views.report_stock, name="report_stock"),
    path("reports/movements/", views.report_movements, name="report_movements"),
]
