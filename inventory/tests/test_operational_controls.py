from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import Role, User
from inventory.clearance import blockers
from inventory.models import DocumentType, GoodsRequest, ItemBalance, RequestPurpose, RequestStatus
from inventory.return_views import custody_totals
from inventory.services import available_stock_for, post_document, reserved_quantity_for
from inventory.workflow import process, receive_purchase_to_warehouse
from .factories import add_bulk_line, new_document, stock_up
from .test_workflow import WorkflowFixtures, png


class ControlTests(WorkflowFixtures, TestCase):
    def setUp(self):
        self.bootstrap()
        for user in (self.employee, self.keeper, self.middle, self.ceo):
            user.signature_png = png()
            user.save(update_fields=["signature_png"])

    def request_for(self, employee, quantity=1, **kwargs):
        return GoodsRequest.objects.create(requester=employee, description="آزمون", requested_quantity=quantity,
                                           quantity=quantity, **kwargs)

    def test_reservation_release_expiry_and_inactive_recipient(self):
        stock_up(self.item, 5, self.keeper)
        first = self.request_for(self.employee, 5)
        second = self.request_for(self.middle, 3)
        process(first.pk, self.keeper, "match", {"item": self.item})
        process(second.pk, self.keeper, "match", {"item": self.item})
        second.refresh_from_db()
        self.assertTrue(second.purchase)
        self.assertEqual(second.status, RequestStatus.SPEC_REVIEW)
        process(second.pk, self.middle, "reject_spec", {"requester_note": "تأمین از انبار"})
        self.assertEqual(reserved_quantity_for(self.item.pk), 5)
        GoodsRequest.objects.filter(pk=first.pk).update(reservation_expires_at=timezone.now()-timedelta(days=1))
        self.assertEqual(available_stock_for(self.item), 5)
        process(second.pk, self.keeper, "match", {"item": self.item})
        self.accept_stock_proposal(second)
        with self.assertRaises(ValidationError):
            process(first.pk, self.keeper, "renew_reservation", {})
        self.middle.is_active = False
        self.middle.save()
        with self.assertRaises(ValidationError):
            process(second.pk, self.keeper, "deliver", {})
        self.assertEqual(ItemBalance.objects.get(item=self.item).quantity, 5)

    def test_increase_needs_consent_and_keeper_cannot_review_own(self):
        stock_up(self.item, 5, self.keeper)
        own = self.request_for(self.keeper)
        with self.assertRaises(PermissionDenied):
            process(own.pk, self.keeper, "match", {"item": self.item})
        req = self.request_for(self.employee)
        process(req.pk, self.keeper, "match", {"item": self.item, "quantity": Decimal("4")})
        req.refresh_from_db()
        self.assertEqual(req.status, RequestStatus.SPEC_REVIEW)
        with self.assertRaises(ValidationError):
            process(req.pk, self.keeper, "deliver", {})
        process(req.pk, self.employee, "confirm_spec", {})
        process(req.pk, self.keeper, "send_approvals", {})
        process(req.pk, self.keeper, "deliver", {})
        self.assertEqual(ItemBalance.objects.get(item=self.item).quantity, 1)

    def test_funding_is_not_payment_and_advance_must_be_settled(self):
        req = self.request_for(self.finance, purchase=True, status=RequestStatus.FINANCE_CHAT,
                               approved_amount=1000, payment_method="تنخواه انباردار")
        with self.assertRaises(PermissionDenied):
            process(req.pk, self.finance, "finance_approve", {"finance_due_date": "1404/01/01"})
        req.requester = self.employee
        req.save()
        with self.assertRaises(ValidationError):
            process(req.pk, self.finance, "finance_approve", {"finance_due_date": "1404/12/31"})
        process(req.pk, self.finance, "finance_approve", {"finance_due_date": "۱۴۰۴/۰۱/۰۱"})
        process(req.pk, self.finance, "finance_funded", {"amount": 1000})
        self.assertEqual(req.paid_amount, 0)
        payment = {"amount": 600, "reference": "TX-1", "paid_on": "1404/01/01", "advance_holder": self.keeper}
        process(req.pk, self.finance, "record_payment", payment)
        with self.assertRaises(ValidationError):
            process(req.pk, self.finance, "record_payment", {**payment, "amount": 100})
        with self.assertRaises(ValidationError):
            process(req.pk, self.keeper, "mark_purchased", {"actual_price_toman": 1200})
        with self.assertRaises(ValidationError):
            process(req.pk, self.keeper, "mark_purchased", {"actual_price_toman": 500})
        req.refresh_from_db()
        self.assertEqual(req.paid_amount, 600)
        self.assertTrue(blockers(self.keeper))
        req.actual_price_toman = 500
        req.purchase_receipt_image = "invoice.png"
        req.status = RequestStatus.PURCHASED
        req.save()
        with self.assertRaises(PermissionDenied):
            process(req.pk, self.finance, "settle_purchase", {})
        process(req.pk, self.finance, "record_payment", {**payment, "refund": True, "reference": "TX-2", "amount": 100})
        process(req.pk, self.finance, "settle_purchase", {})
        self.assertFalse(blockers(self.keeper))
        self.assertEqual(req.outstanding, 0)
        with self.assertRaises(ValidationError):
            receive_purchase_to_warehouse(req.pk, self.keeper, item=self.item, quantity=1)

    def test_use_and_return_share_remaining_and_issue_cost(self):
        doc = new_document(DocumentType.RECEIPT, self.keeper)
        line = add_bulk_line(doc, self.item, 4)
        line.total_cost = 1000
        line.save()
        post_document(doc.pk, self.keeper)
        req = self.request_for(self.employee, 3, purpose=RequestPurpose.CONSUMPTION)
        process(req.pk, self.keeper, "match", {"item": self.item})
        self.accept_stock_proposal(req)
        process(req.pk, self.keeper, "deliver", {})
        req.refresh_from_db()
        self.assertEqual(req.document.lines.get().total_cost, 750)
        process(req.pk, self.employee, "dispute_delivery", {"reason": "کسری"})
        with self.assertRaises(ValidationError):
            process(req.pk, self.employee, "confirm_delivery", {})
        process(req.pk, self.keeper, "resolve_delivery", {"reason": "رفع شد"})
        process(req.pk, self.employee, "confirm_delivery", {})
        self.client.force_login(self.employee)
        url = reverse("inventory:request_line", args=[req.pk])
        response = self.client.post(url, {"action": "report_use", "quantity": "2", "reason": "مصرف قطعه"})
        self.assertEqual(response.status_code, 302)
        use = req.uses.get()
        return_url = reverse("inventory:return_create", args=[req.pk])
        self.assertEqual(self.client.post(return_url, {"quantity": "2"}).status_code, 200)
        self.assertEqual(self.client.post(return_url, {"quantity": "1"}).status_code, 302)
        self.client.force_login(self.middle)
        self.assertEqual(self.client.post(url, {"action": "approve_use", "use_id": use.pk}).status_code, 302)
        self.client.force_login(self.keeper)
        self.client.post(reverse("inventory:return_approve", args=[req.returns.get().pk]))
        self.assertEqual(custody_totals(req)[0], 0)
        self.assertEqual(ItemBalance.objects.get(item=self.item).stock_value, 500)
        self.assertFalse(blockers(self.employee))

    def test_transfer_requires_acceptance_and_moves_responsibility(self):
        req = self.new()
        req.purpose = RequestPurpose.EQUIPMENT
        req.save()
        process(req.pk, self.keeper, "deliver", {})
        process(req.pk, self.employee, "confirm_delivery", {})
        target = User.objects.create(username="target", role=Role.EMPLOYEE)
        process(req.pk, self.employee, "transfer", {"recipient": target})
        self.assertTrue(blockers(self.employee))
        self.assertTrue(blockers(target))
        process(req.pk, target, "accept_transfer", {})
        self.assertFalse(blockers(self.employee))
        self.assertTrue(blockers(target))
        self.client.force_login(self.employee)
        self.assertEqual(self.client.get(reverse("inventory:return_create", args=[req.pk])).status_code, 404)
