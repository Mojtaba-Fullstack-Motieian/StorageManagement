"""تست محدودیت دسترسی نقش‌ها (کنترل سمت سرور)."""
from django.core.exceptions import PermissionDenied
from django.test import TestCase

from inventory import services
from inventory.models import DocumentStatus, DocumentType

from . import factories as f


class RolePermissionTests(TestCase):
    def setUp(self):
        self.manager = f.make_manager()
        self.keeper = f.make_storekeeper()
        self.viewer = f.make_viewer()
        self.item = f.make_bulk_item()

    def test_storekeeper_can_post_receipt(self):
        document = f.new_document(DocumentType.RECEIPT, self.keeper)
        f.add_bulk_line(document, self.item, 3)
        services.post_document(document.pk, self.keeper)
        document.refresh_from_db()
        self.assertEqual(document.status, DocumentStatus.POSTED)

    def test_storekeeper_can_post_issue(self):
        f.stock_up(self.item, 10, self.keeper)
        document = f.new_document(
            DocumentType.ISSUE, self.keeper, recipient_name="واحد فنی", issue_reason="تعمیر"
        )
        f.add_bulk_line(document, self.item, 2, direction="out")
        services.post_document(document.pk, self.keeper)
        document.refresh_from_db()
        self.assertEqual(document.status, DocumentStatus.POSTED)

    def test_ceo_cannot_post_opening(self):
        document = f.new_document(DocumentType.OPENING, self.keeper)
        f.add_bulk_line(document, self.item, 10)

        with self.assertRaises(PermissionDenied):
            services.post_document(document.pk, self.manager)
        document.refresh_from_db()
        self.assertEqual(document.status, DocumentStatus.DRAFT)
        self.item.refresh_from_db()
        self.assertEqual(self.item.stock, 0)

    def test_storekeeper_cannot_post_adjustment_and_ceo_can(self):
        f.stock_up(self.item, 10, self.keeper)
        document = f.new_document(
            DocumentType.ADJUSTMENT, self.keeper, adjustment_reason="اصلاح"
        )
        f.add_bulk_line(document, self.item, 1)

        with self.assertRaises(PermissionDenied):
            services.post_document(document.pk, self.keeper)

        services.post_document(document.pk, self.manager)
        self.item.refresh_from_db()
        self.assertEqual(self.item.stock, 11)

    def test_storekeeper_can_post_opening_and_ceo_posts_adjustment(self):
        opening = f.new_document(DocumentType.OPENING, self.keeper)
        f.add_bulk_line(opening, self.item, 50)
        services.post_document(opening.pk, self.keeper)
        self.item.refresh_from_db()
        self.assertEqual(self.item.stock, 50)

        adjustment = f.new_document(
            DocumentType.ADJUSTMENT, self.keeper, adjustment_reason="شمارش"
        )
        f.add_bulk_line(adjustment, self.item, 5, direction="out")
        services.post_document(adjustment.pk, self.manager)
        self.item.refresh_from_db()
        self.assertEqual(self.item.stock, 45)

    def test_viewer_cannot_create_documents(self):
        self.client.force_login(self.viewer)
        response = self.client.get("/documents/new/receipt/")
        self.assertEqual(response.status_code, 403)

    def test_viewer_cannot_create_item(self):
        self.client.force_login(self.viewer)
        response = self.client.get("/items/new/")
        self.assertEqual(response.status_code, 403)

    def test_viewer_cannot_post_document_via_url(self):
        document = f.new_document(DocumentType.RECEIPT, self.keeper)
        f.add_bulk_line(document, self.item, 3)
        self.client.force_login(self.viewer)
        response = self.client.post(f"/documents/{document.pk}/post/")
        self.assertEqual(response.status_code, 403)
        document.refresh_from_db()
        self.assertEqual(document.status, DocumentStatus.DRAFT)

    def test_unresolved_viewer_cannot_read_lists(self):
        self.client.force_login(self.viewer)
        for url in ("/", "/items/", "/documents/", "/reports/stock/", "/reports/movements/"):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 403, msg=url)

    def test_storekeeper_cannot_manage_users(self):
        self.client.force_login(self.keeper)
        self.assertEqual(self.client.get("/users/").status_code, 403)

    def test_manager_can_manage_users(self):
        self.client.force_login(self.manager)
        self.assertEqual(self.client.get("/users/").status_code, 200)

    def test_anonymous_redirected_to_login(self):
        response = self.client.get("/items/")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response["Location"])
