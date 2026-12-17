from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from accounts.models import Role, User
from inventory.models import DocumentType, GoodsReturn, ItemUnitStatus, RequestPurpose
from inventory.services import post_document
from .factories import add_bulk_line, add_serial_out_line, make_bulk_item, make_serial_item, new_document, stock_up
from .test_workflow import WorkflowFixtures, request_payload


class ReturnsTests(WorkflowFixtures, TestCase):
    def setUp(self):
        self.bootstrap()
        self.other = User.objects.create(username="other", role=Role.EMPLOYEE)

    def deliver(self, serial=False):
        item = make_serial_item() if serial else make_bulk_item(code="RETURN-BULK")
        stock_up(item, 5, self.keeper)
        document = new_document(DocumentType.ISSUE, self.keeper, recipient_name="employee", issue_reason="درخواست")
        if serial:
            add_serial_out_line(document, item, list(item.units.order_by("pk")[:3]))
        else:
            add_bulk_line(document, item, 3)
        req = document.goods_request
        req.requester = self.employee
        req.purpose = RequestPurpose.LOAN
        req.save()
        post_document(document.pk, self.keeper)
        item.refresh_from_db()
        req.refresh_from_db()
        return req, item

    def test_purpose_required_for_each_new_request(self):
        self.employee.signature_png = b"signature"
        self.employee.save()
        self.client.force_login(self.employee)
        data = request_payload(["کالا"], self.project.pk, self.task.pk)
        data["lines-0-purpose"] = ""
        response = self.client.post(reverse("inventory:request_create"), data)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(self.employee.goodsrequest_set.exists())
        data["lines-0-purpose"] = RequestPurpose.PROJECT
        self.assertEqual(self.client.post(reverse("inventory:request_create"), data).status_code, 302)
        self.assertEqual(self.employee.goodsrequest_set.get().purpose, RequestPurpose.PROJECT)

    def test_partial_returns_require_approval_and_cannot_exceed_delivery(self):
        req, item = self.deliver()
        self.client.force_login(self.employee)
        url = reverse("inventory:return_create", args=[req.pk])
        self.assertContains(self.client.get(reverse("inventory:holdings")), item.name)
        self.assertEqual(self.client.post(url, {"quantity": "2", "reason": ""}).status_code, 302)
        item.refresh_from_db()
        self.assertEqual(item.stock, Decimal("2"))
        self.assertEqual(self.client.post(url, {"quantity": "2"}).status_code, 200)
        self.assertEqual(GoodsReturn.objects.count(), 1)
        row = GoodsReturn.objects.get()
        self.assertEqual(self.client.post(reverse("inventory:return_approve", args=[row.pk])).status_code, 403)
        self.client.force_login(self.keeper)
        self.assertContains(self.client.get(reverse("inventory:return_queue")), self.employee.username)
        self.client.post(reverse("inventory:return_approve", args=[row.pk]))
        item.refresh_from_db()
        row.refresh_from_db()
        self.assertEqual(item.stock, Decimal("4"))
        self.assertEqual(row.document.related_document_id, req.document.pk)
        self.client.post(reverse("inventory:return_approve", args=[row.pk]))
        item.refresh_from_db()
        self.assertEqual(item.stock, Decimal("4"))
        self.client.force_login(self.employee)
        self.assertEqual(self.client.post(url, {"quantity": "1", "reason": "پایان کار"}).status_code, 302)
        self.client.force_login(self.keeper)
        self.client.post(reverse("inventory:return_approve", args=[GoodsReturn.objects.latest("pk").pk]))
        item.refresh_from_db()
        self.assertEqual(item.stock, Decimal("5"))

    def test_other_users_cannot_return_or_see_another_users_holdings(self):
        req, item = self.deliver()
        self.client.force_login(self.other)
        self.assertNotContains(self.client.get(reverse("inventory:holdings")), item.name)
        self.assertEqual(self.client.post(reverse("inventory:return_create", args=[req.pk]), {"quantity": "1"}).status_code, 404)
        self.assertEqual(self.client.get(reverse("inventory:holdings") + "?scope=warehouse").status_code, 403)

    def test_serial_return_restores_same_unit_and_rejects_mismatch(self):
        req, item = self.deliver(serial=True)
        unit = item.units.filter(status=ItemUnitStatus.ISSUED).first()
        self.client.force_login(self.employee)
        url = reverse("inventory:return_create", args=[req.pk])
        self.assertEqual(self.client.post(url, {"quantity": "2", "units": [unit.pk]}).status_code, 200)
        self.assertEqual(self.client.post(url, {"quantity": "1", "units": [unit.pk]}).status_code, 302)
        self.assertEqual(self.client.post(url, {"quantity": "1", "units": [unit.pk]}).status_code, 200)
        self.client.force_login(self.keeper)
        self.client.post(reverse("inventory:return_approve", args=[GoodsReturn.objects.get().pk]))
        unit.refresh_from_db()
        item.refresh_from_db()
        self.assertEqual(unit.status, ItemUnitStatus.IN_STOCK)
        self.assertEqual(item.units.count(), 5)
        self.assertEqual(item.stock, Decimal("3"))
