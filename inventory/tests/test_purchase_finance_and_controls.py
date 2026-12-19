from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import TestCase
from django.urls import reverse

from accounts.models import Role, User
from inventory.models import (
    AdjustmentRequestStatus,
    ApprovalPolicy,
    Category,
    Document,
    DocumentStatus,
    DocumentType,
    GoodsRequest,
    Item,
    ItemBalance,
    ItemClass,
    ItemUnit,
    ItemUnitStatus,
    LineDirection,
    Project,
    PurchaseChatMessage,
    RequestCase,
    RequestPurpose,
    RequestStatus as State,
    StockAdjustmentRequest,
    Task,
    TrackingMode,
    Unit,
)
from inventory.services import available_stock_for, next_document_number, post_document, reserved_quantity_for
from inventory.tests.test_workflow import png, request_payload


class PurchaseFinanceAndControlsTests(TestCase):
    def setUp(self):
        Unit.objects.get_or_create(code="pcs", defaults={"name": "عدد", "allow_decimal": False})
        self.cat = Category.objects.create(name="تجهیزات شبکه")
        self.ceo = User.objects.create_user("S.Ceo", password="p", role=Role.CEO, first_name="مدیر", last_name="عامل")
        self.middle = User.objects.create_user("S.Mid", password="p", role=Role.MIDDLE, first_name="مدیر", last_name="میانی")
        self.keeper = User.objects.create_user("S.Keep", password="p", role=Role.STOREKEEPER, first_name="انبار", last_name="دار")
        self.finance = User.objects.create_user("S.Fin", password="p", role=Role.FINANCE, first_name="مدیر", last_name="مالی")
        self.emp = User.objects.create_user(
            "S.Emp", password="p", role=Role.EMPLOYEE, supervisor=self.middle, first_name="کارمند", last_name="با سرپرست"
        )
        self.emp_free = User.objects.create_user(
            "S.Free", password="p", role=Role.EMPLOYEE, supervisor=None, first_name="کارمند", last_name="مستقل"
        )
        for u in (self.ceo, self.middle, self.keeper, self.finance, self.emp, self.emp_free):
            u.signature_png = png()
            u.save(update_fields=["signature_png"])
        self.project = Project.objects.create(code="P-1", name="پروژه تست", created_by=self.ceo)
        self.task = Task.objects.create(project=self.project, name="تسک ۱", created_by=self.middle)

    def _create_item(self, name, code, stock=Decimal("0"), policy=ApprovalPolicy.MIDDLE, tracking=TrackingMode.BULK):
        item = Item.objects.create(
            name=name,
            internal_code=code,
            category=self.cat,
            item_class=ItemClass.GENERAL,
            unit="pcs",
            tracking_mode=tracking,
            consumable=False,
            project_related=True,
            project=self.project,
            approval_policy=policy,
            created_by=self.keeper,
        )
        ItemBalance.objects.get_or_create(item=item)
        if stock > 0 and tracking == TrackingMode.BULK:
            from django.utils import timezone
            today = timezone.localdate()
            doc = Document.objects.create(
                doc_type=DocumentType.RECEIPT,
                date=today,
                number=next_document_number(DocumentType.RECEIPT, today),
                submission_token=f"seed-{code}",
                created_by=self.keeper,
            )
            doc.lines.create(item=item, quantity=stock)
            post_document(doc.pk, self.keeper)
            item = Item.objects.select_related("balance").get(pk=item.pk)
        return item

    def test_review_hides_item_fields_until_decision_and_accepts_existing_purchase_item(self):
        item = self._create_item("کالای شناخته‌شده", "KNOWN-01")
        req = GoodsRequest.objects.create(
            requester=self.emp, description="نیاز به خرید", requested_quantity=2, quantity=2,
        )
        url = reverse("inventory:request_line", args=[req.pk])
        self.client.force_login(self.keeper)
        page = self.client.get(url)
        self.assertContains(page, 'data-decision-section="match" hidden')
        self.assertNotContains(page, 'name="decision" value="purchase"')
        self.assertContains(page, reverse("inventory:purchase_new_item", args=[req.pk]))
        self.assertEqual(self.client.post(url, {
            "action": "review", "decision": "purchase", "item": item.pk, "reason": "موجود نیست",
        }).status_code, 302)
        req.refresh_from_db()
        self.assertEqual((req.status, req.item_id), (State.SPEC_REVIEW, item.pk))
        self.assertTrue(req.purchase)
        self.assertEqual(item.stock, 0)
        previous = req.revision
        replacement = self._create_item("کالای جایگزین", "KNOWN-02")
        self.assertContains(self.client.get(url), "ویرایش پیشنهاد")
        self.client.post(url, {"action": "review", "item": replacement.pk})
        req.refresh_from_db()
        self.assertEqual(req.item_id, replacement.pk)
        self.client.force_login(self.emp)
        self.assertContains(self.client.post(url, {"action": "confirm_spec", "revision": previous}), "پیشنهاد تغییر کرده")
        req.refresh_from_db()
        self.assertEqual(req.status, State.SPEC_REVIEW)

    def test_replace_purchase_before_funding_requires_new_approval(self):
        original = self._create_item("کالای اول", "FIRST-01")
        replacement = self._create_item("کالای دوم", "SECOND-01")
        req = GoodsRequest.objects.create(
            requester=self.emp, description="خرید باقیمانده", requested_quantity=6, quantity=6,
            purchase=True, item=original, status=State.FINANCE_WAIT, approved_amount=500,
            estimated_price_toman=500, finance=self.finance, payment_method="سایر",
            vendor_name="فروشنده قبلی", finance_due_date="1405/10/05", confirmed_quantity=6,
        )
        url = reverse("inventory:request_line", args=[req.pk])
        self.client.force_login(self.keeper)
        self.assertEqual(self.client.post(url, {"action": "review", "item": replacement.pk}).status_code, 302)
        req.refresh_from_db()
        self.assertEqual((req.status, req.item, req.quantity), (State.SPEC_REVIEW, replacement, 6))
        self.assertEqual((req.confirmed_quantity, req.approved_amount, req.estimated_price_toman, req.finance_id),
                         (None, None, None, None))
        self.assertEqual((req.vendor_name, req.payment_method, req.finance_due_date), ("", "", ""))
        if connection.vendor == "postgresql":
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT actor ->> 'id', before_data ->> 'item_id', after_data ->> 'item_id',
                           occurred_at, changed_fields
                    FROM warehouse_change_history
                    WHERE table_name = 'inventory_goodsrequest' AND row_id = %s AND operation = 'UPDATE'
                    ORDER BY id DESC LIMIT 1
                    """,
                    [str(req.pk)],
                )
                actor_id, prior_item, next_item, at, fields = cursor.fetchone()
            self.assertEqual((actor_id, prior_item, next_item), (str(self.keeper.pk), str(original.pk), str(replacement.pk)))
            self.assertIsNotNone(at)
            self.assertIn("item_id", fields)
        GoodsRequest.objects.filter(pk=req.pk).update(status=State.FINANCE_FUNDED, funded_amount=500)
        self.assertEqual(self.client.post(url, {"action": "review", "item": original.pk}).status_code, 403)

    def test_new_purchase_item_is_created_only_on_atomic_receipt_and_surplus_remains(self):
        case = RequestCase.objects.create(requester=self.emp, project=self.project, task=self.task)
        req = GoodsRequest.objects.create(
            case=case, requester=self.emp, description="تجهیز جدید", requested_quantity=2, quantity=2,
        )
        line_url = reverse("inventory:request_line", args=[req.pk])
        form_url = reverse("inventory:purchase_new_item", args=[req.pk])
        receive_url = reverse("inventory:purchase_receive", args=[req.pk])
        self.client.force_login(self.emp)
        self.assertEqual(self.client.get(form_url).status_code, 403)
        self.client.force_login(self.keeper)
        response = self.client.get(form_url)
        self.assertContains(response, "تعداد خرید")
        self.assertContains(response, "قیمت نهایی")
        data = {
            "name": "دستگاه آزمایشی تازه",
            "internal_code": "PENDING-01",
            "category": self.cat.pk,
            "item_class": ItemClass.GENERAL,
            "condition": "new",
            "unit": "pcs",
            "tracking_mode": TrackingMode.SERIAL,
            "consumable": "0", "project_related": "0",
            "approval_policy": ApprovalPolicy.MIDDLE,
            "purchase_quantity": "3", "final_price": "15000",
            "vendor_name": "فروشنده آزمایشی",
        }
        self.assertContains(self.client.post(form_url, {**data, "purchase_quantity": "1"}), "کمتر از مقدار درخواستی")
        self.assertRedirects(self.client.post(form_url, data), line_url)
        req.refresh_from_db()
        self.assertEqual((req.status, req.purchase_quantity, req.estimated_price_toman), (State.SPEC_REVIEW, 3, 15000))
        self.assertIsNone(req.item_id)
        self.assertIsNone(req.actual_price_toman)
        self.assertFalse(Item.objects.filter(internal_code="PENDING-01").exists())
        self.assertContains(self.client.post(reverse("inventory:item_create"), data), "به یک خرید در جریان اختصاص دارد")
        self.assertTrue(req.auditevent_set.get(kind="new_item_purchase").signature_png)
        self.assertEqual(self.client.post(line_url, {"action": "send_approvals"}).status_code, 403)

        self.client.force_login(self.emp)
        self.assertContains(self.client.get(line_url), "دستگاه آزمایشی تازه")
        self.assertEqual(self.client.post(line_url, {"action": "confirm_spec", "revision": req.revision}).status_code, 302)
        self.client.force_login(self.keeper)
        self.assertEqual(self.client.post(line_url, {"action": "send_approvals"}).status_code, 302)
        for reviewer, status in ((self.middle, State.MIDDLE), (self.ceo, State.CEO)):
            req.refresh_from_db()
            self.assertEqual(req.status, status)
            self.client.force_login(reviewer)
            self.assertEqual(self.client.post(line_url, {"action": "approve", "revision": req.revision}).status_code, 302)
        req.refresh_from_db()
        self.assertEqual((req.status, req.approved_amount), (State.FINANCE_CHAT, 15000))
        self.client.force_login(self.finance)
        self.assertEqual(self.client.post(line_url, {
            "action": "finance_approve", "finance_due_date": "1405/10/05",
            "payment_method": "سایر",
        }).status_code, 302)
        self.assertEqual(self.client.post(line_url, {"action": "finance_funded", "amount": "15000"}).status_code, 302)
        self.client.force_login(self.keeper)
        self.assertEqual(self.client.post(line_url, {
            "action": "mark_purchased", "actual_price_toman": "15000",
            "purchase_receipt_image": SimpleUploadedFile("draft-invoice.png", png(), content_type="image/png"),
        }).status_code, 302)
        self.assertFalse(Item.objects.filter(internal_code="PENDING-01").exists())
        self.assertContains(self.client.get(receive_url), "دستگاه آزمایشی تازه")
        self.assertContains(self.client.post(receive_url, {"serial_numbers": "P-1"}), "شماره سریال وارد کنید")
        self.assertFalse(Item.objects.filter(internal_code="PENDING-01").exists())
        self.assertRedirects(self.client.post(receive_url, {"serial_numbers": "P-1\nP-2\nP-3"}), line_url)
        req.refresh_from_db()
        self.assertEqual(req.status, State.READY)
        self.assertFalse(req.pending_item_data)
        item = req.item
        self.assertEqual(item.stock, 3)
        self.assertEqual(req.purchase_receipt_document.lines.get().total_cost, 15000)
        self.assertEqual(self.client.post(receive_url, {}).status_code, 302)
        units = list(item.units.order_by("pk").values_list("pk", flat=True)[:2])
        self.assertEqual(self.client.post(line_url, {"action": "deliver", "units": units}).status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.status, State.DELIVERED)
        self.assertEqual(ItemBalance.objects.get(item=item).quantity, 1)

    def test_full_purchase_finance_receive_deliver_holdings_and_confirm(self):
        # 1. Employee submits a loan request for a serial item not in stock
        self.client.force_login(self.emp)
        payload = request_payload(["سوئیچ ۲۴ پورت"], self.project.pk, self.task.pk)
        payload["lines-0-purpose"] = RequestPurpose.LOAN
        payload["lines-0-requested_quantity"] = "2"
        self.assertEqual(self.client.post(reverse("inventory:request_create"), payload).status_code, 302)
        req = GoodsRequest.objects.get()
        line_url = reverse("inventory:request_line", args=[req.pk])
        chat_url = reverse("inventory:finance_chat_send", args=[req.pk])

        self.client.force_login(self.keeper)
        proposed = self._create_item("سوئیچ پیشنهادی", "SW-INITIAL")
        self.client.post(line_url, {"action": "review", "item": proposed.pk})
        req.refresh_from_db()
        self.assertEqual(req.status, State.SPEC_REVIEW)
        self.assertNotContains(self.client.get(line_url), 'id="finance-chat"')
        self.assertEqual(self.client.post(chat_url, {"message": "پیام قبل از مجوز"}).status_code, 403)
        self.client.force_login(self.emp)
        self.client.post(line_url, {"action": "confirm_spec", "revision": req.revision})
        req.refresh_from_db()
        self.assertEqual(req.status, State.SPEC_CONFIRMED)

        # 5. Storekeeper enters estimated price + vendor + payment method -> MIDDLE (before CEO!)
        self.client.force_login(self.keeper)
        self.client.post(line_url, {
            "action": "submit_finance_price",
            "estimated_price_toman": "15000000",
            "vendor_name": "فروشگاه شبکه گستر",
            "payment_method": "واریز مستقیم مالی به فروشنده",
        })
        req.refresh_from_db()
        self.assertEqual(req.status, State.MIDDLE)
        self.assertEqual(req.estimated_price_toman, Decimal("15000000"))
        self.assertEqual(req.vendor_name, "فروشگاه شبکه گستر")
        self.assertEqual(req.payment_method, "")

        self.client.force_login(self.middle)
        self.client.post(line_url, {"action": "approve", "revision": req.revision})
        req.refresh_from_db()
        self.assertEqual(req.status, State.CEO)

        self.client.force_login(self.finance)
        self.assertNotContains(self.client.get(line_url), 'id="finance-chat"')
        self.assertEqual(self.client.post(chat_url, {"message": "پیام قبل از تصویب"}).status_code, 403)
        self.assertFalse(PurchaseChatMessage.objects.filter(goods_request=req).exists())

        self.client.force_login(self.ceo)
        ceo_html = self.client.get(line_url).content.decode("utf-8")
        self.assertIn("15000000", ceo_html)
        self.assertIn("فروشگاه شبکه گستر", ceo_html)
        self.assertNotIn("واریز مستقیم مالی به فروشنده", ceo_html)
        self.client.post(line_url, {"action": "approve", "revision": req.revision})
        req.refresh_from_db()
        self.assertEqual(req.status, State.FINANCE_CHAT)
        self.assertEqual(req.finance_id, self.finance.pk)

        # 7. Storekeeper CANNOT reject or fund finance (403); Finance CAN!
        self.client.force_login(self.keeper)
        self.assertEqual(
            self.client.post(line_url, {"action": "finance_reject", "reason": "نباید بتواند"}).status_code,
            403,
        )

        # Independent Finance chat works in FINANCE_CHAT
        self.assertContains(self.client.get(line_url), 'id="finance-chat"')
        self.assertEqual(self.client.post(chat_url, {"message": "فاکتور رسمی دارد"}).status_code, 302)
        self.assertEqual(PurchaseChatMessage.objects.filter(goods_request=req).count(), 1)

        # 8. Finance approves -> FINANCE_WAIT, and still sees it in approvals queue + commitments!
        self.client.force_login(self.finance)
        self.assertContains(self.client.get(line_url), "فاکتور رسمی دارد")
        self.assertContains(self.client.get(line_url), "روش پرداخت توافق‌شده با انباردار")
        self.client.post(line_url, {"action": "finance_approve", "finance_due_date": "1405/10/05"})
        req.refresh_from_db()
        self.assertEqual(req.status, State.FINANCE_CHAT)
        self.client.post(line_url, {
            "action": "finance_approve",
            "payment_method": "واریز مستقیم مالی به فروشنده",
            "finance_due_date": "1405/10/05",
            "finance_note": "پرداخت سه‌شنبه",
        })
        req.refresh_from_db()
        self.assertEqual(req.status, State.FINANCE_WAIT)
        self.assertEqual(req.payment_method, "واریز مستقیم مالی به فروشنده")
        self.assertContains(self.client.get(reverse("inventory:requests_approvals")), "سوئیچ ۲۴ پورت")
        commitments_resp = self.client.get(reverse("inventory:finance_commitments"))
        self.assertContains(commitments_resp, "فروشگاه شبکه گستر")
        self.assertContains(commitments_resp, "15000000")

        # Storekeeper cannot mark funded; Finance marks funded -> FINANCE_FUNDED
        self.client.force_login(self.keeper)
        self.assertEqual(self.client.post(line_url, {"action": "finance_funded"}).status_code, 403)

        self.client.force_login(self.finance)
        self.client.post(line_url, {"action": "finance_funded", "amount": "15000000"})
        req.refresh_from_db()
        self.assertEqual(req.status, State.FINANCE_FUNDED)

        # Finance chat stays open even AFTER FINANCE_CHAT!
        self.assertEqual(self.client.post(chat_url, {"message": "واریز انجام شد"}).status_code, 302)
        self.assertEqual(PurchaseChatMessage.objects.filter(goods_request=req).count(), 2)

        # 9. Storekeeper marks purchased with actual price -> PURCHASED
        self.client.force_login(self.keeper)
        self.client.post(line_url, {
            "action": "mark_purchased",
            "actual_price_toman": "14800000",
            "purchase_receipt_image": SimpleUploadedFile("invoice.png", png(), content_type="image/png"),
        })
        req.refresh_from_db()
        self.assertEqual(req.status, State.PURCHASED)
        self.assertEqual(req.actual_price_toman, Decimal("14800000"))

        # 10. Storekeeper creates a NEW serial item via item_create?next=purchase_receive, then receives 3 units (2 for req + 1 surplus!)
        receive_url = reverse("inventory:purchase_receive", args=[req.pk])
        create_resp = self.client.post(reverse("inventory:item_create"), {
            "next": receive_url,
            "name": "سوئیچ ۲۴ پورت D-Link",
            "internal_code": "SW-24-NEW",
            "category": self.cat.pk,
            "item_class": ItemClass.GENERAL,
            "condition": "new",
            "unit": "pcs",
            "tracking_mode": TrackingMode.SERIAL,
            "consumable": "0",
            "project_related": "1",
            "project": self.project.pk,
            "approval_policy": ApprovalPolicy.BOTH,
            "is_active": "on",
        })
        new_item = Item.objects.get(internal_code="SW-24-NEW")
        self.assertRedirects(create_resp, f"{receive_url}?item={new_item.pk}")
        self.client.post(line_url, {"action": "propose_item", "item": new_item.pk, "reason": "تطبیق فاکتور"})
        for actor, action in ((self.emp, "accept_item"), (self.ceo, "approve_item")):
            self.client.force_login(actor)
            self.assertEqual(self.client.post(line_url, {"action": action, "proposal_id": new_item.pk}).status_code, 302)
        self.client.force_login(self.keeper)

        rec_resp = self.client.post(receive_url, {
            "item": new_item.pk,
            "received_quantity": "3",
            "serial_numbers": "SN-SW-01\nSN-SW-02\nSN-SW-03",
        })
        self.assertRedirects(rec_resp, line_url)
        req.refresh_from_db()
        self.assertEqual(req.status, State.READY)
        self.assertEqual(req.item_id, new_item.pk)
        self.assertIsNotNone(req.purchase_receipt_document_id)
        self.assertEqual(ItemBalance.objects.get(item=new_item).quantity, Decimal("3"))
        self.assertEqual(ItemUnit.objects.filter(item=new_item, status=ItemUnitStatus.IN_STOCK).count(), 3)

        # 11. Storekeeper delivers 2 serial units -> ISSUE document posted, 1 surplus unit stays in stock!
        units_to_deliver = list(ItemUnit.objects.filter(item=new_item, status=ItemUnitStatus.IN_STOCK).order_by("id")[:2])
        self.client.post(line_url, {"action": "deliver", "units": [u.pk for u in units_to_deliver]})
        req.refresh_from_db()
        self.assertEqual(req.status, State.DELIVERED)
        self.assertEqual(ItemBalance.objects.get(item=new_item).quantity, Decimal("1"))

        receipt_file = SimpleUploadedFile("receipt.png", png(), content_type="image/png")
        response = self.client.post(line_url, {
            "action": "upload_purchase_receipt",
            "purchase_receipt_image": receipt_file,
        })
        self.assertEqual(response.status_code, 403)
        req.refresh_from_db()
        self.assertTrue(bool(req.purchase_receipt_image))

        # 12. Purchased loan/serial item appears in requester's holdings AND requester confirms delivery!
        self.client.force_login(self.emp)
        holdings_resp = self.client.get(reverse("inventory:holdings"))
        self.assertContains(holdings_resp, "سوئیچ ۲۴ پورت D-Link")
        self.assertContains(holdings_resp, "در انتظار تأیید دریافت")
        confirm_resp = self.client.post(reverse("inventory:confirm_delivery", args=[req.pk]), {
            "next": reverse("inventory:holdings"),
        })
        self.assertRedirects(confirm_resp, reverse("inventory:holdings"))
        req.refresh_from_db()
        self.assertIsNotNone(req.received_confirmed_at)
        self.assertEqual(req.received_confirmed_by_id, self.emp.pk)
        self.assertContains(self.client.get(reverse("inventory:holdings")), "دریافت تأیید شد")

    def test_no_supervisor_employee_skips_middle_manager(self):
        item = self._create_item("آچار فرانسه", "WR-01", stock=Decimal("5"), policy=ApprovalPolicy.MIDDLE)
        self.client.force_login(self.emp_free)
        self.client.post(reverse("inventory:request_create"), request_payload(["آچار"], self.project.pk, self.task.pk))
        req = GoodsRequest.objects.get()
        line_url = reverse("inventory:request_line", args=[req.pk])

        # Stock request with MIDDLE policy skips middle and goes straight to CEO!
        self.client.force_login(self.keeper)
        self.client.post(line_url, {"action": "review", "decision": "match", "item": item.pk, "quantity": "1"})
        self.client.force_login(self.emp_free)
        req.refresh_from_db()
        self.client.post(line_url, {"action": "confirm_spec", "revision": req.revision})
        self.client.force_login(self.keeper)
        self.client.post(line_url, {"action": "send_approvals"})
        req.refresh_from_db()
        self.assertEqual(req.status, State.CEO)
        self.assertIsNone(req.middle_id)

        self.client.force_login(self.emp_free)
        self.client.post(reverse("inventory:request_create"), request_payload(["مولتی‌متر"], self.project.pk, self.task.pk))
        preq = GoodsRequest.objects.exclude(pk=req.pk).get()
        purl = reverse("inventory:request_line", args=[preq.pk])

        self.client.force_login(self.keeper)
        proposed = self._create_item("مولتی‌متر", "MTR-01")
        self.client.post(purl, {"action": "review", "item": proposed.pk})
        preq.refresh_from_db()
        self.assertEqual(preq.status, State.SPEC_REVIEW)

        self.client.force_login(self.emp_free)
        self.client.post(purl, {"action": "confirm_spec", "revision": preq.revision})
        self.client.force_login(self.keeper)
        self.client.post(purl, {
            "action": "submit_finance_price",
            "estimated_price_toman": "8000000",
            "vendor_name": "الکتروپارت",
            "payment_method": "تنخواه انباردار",
        })
        preq.refresh_from_db()
        self.assertEqual(preq.status, State.CEO)

        self.client.force_login(self.ceo)
        self.client.post(purl, {"action": "approve", "revision": preq.revision})
        preq.refresh_from_db()
        self.assertEqual(preq.status, State.FINANCE_CHAT)

    def test_inventory_reservation_and_split_uses_free_stock(self):
        item = self._create_item("کابل HDMI", "HDMI-01", stock=Decimal("5"), policy=ApprovalPolicy.MIDDLE)
        self.client.force_login(self.emp)
        p1 = request_payload(["کابل"], self.project.pk, self.task.pk)
        p1["lines-0-requested_quantity"] = "4"
        self.client.post(reverse("inventory:request_create"), p1)
        r1 = GoodsRequest.objects.get()

        # Storekeeper matches r1 -> 4 units reserved, 1 unit free
        self.client.force_login(self.keeper)
        self.client.post(reverse("inventory:request_line", args=[r1.pk]), {
            "action": "review", "decision": "match", "item": item.pk, "quantity": "4",
        })
        self.assertEqual(reserved_quantity_for(item.pk), Decimal("4"))
        self.assertEqual(available_stock_for(item), Decimal("1"))

        # Second employee requests 3 units -> split proposes 1 from free stock + 2 purchase!
        self.client.force_login(self.emp_free)
        p2 = request_payload(["کابل"], self.project.pk, self.task.pk)
        p2["lines-0-requested_quantity"] = "3"
        self.client.post(reverse("inventory:request_create"), p2)
        r2 = GoodsRequest.objects.exclude(pk=r1.pk).get()

        self.client.force_login(self.keeper)
        self.client.post(reverse("inventory:request_line", args=[r2.pk]), {
            "action": "review", "decision": "match", "item": item.pk, "quantity": "3",
        })
        r2.refresh_from_db()
        self.assertEqual(r2.status, State.SPLIT_REVIEW)
        self.assertEqual(r2.available_quantity, Decimal("1"))
        self.assertEqual(r2.shortfall_quantity, Decimal("2"))

        # Stock report displays reservation info
        report_html = self.client.get(reverse("inventory:report_stock")).content.decode("utf-8")
        self.assertIn("رزروشده", report_html)
        self.assertIn("موجودی آزاد", report_html)

    def test_ceo_approved_stock_adjustment_and_opening_blocked(self):
        item = self._create_item("موس بی‌سیم", "MS-01", stock=Decimal("10"), policy=ApprovalPolicy.NONE)
        self.client.force_login(self.keeper)

        # Opening document creation is blocked (403)
        self.assertEqual(self.client.get(reverse("inventory:document_create", args=["opening"])).status_code, 403)
        # Direct adjustment document creation redirects to adjustment_create
        self.assertRedirects(
            self.client.get(reverse("inventory:document_create", args=["adjustment"])),
            reverse("inventory:adjustment_create"),
        )

        # Storekeeper submits an adjustment request (-3 units)
        resp = self.client.post(reverse("inventory:adjustment_create"), {
            "item": item.pk,
            "direction": LineDirection.OUT,
            "quantity": "3",
            "reason": "کسر در انبارگردانی",
        })
        adj = StockAdjustmentRequest.objects.get()
        self.assertRedirects(resp, reverse("inventory:adjustment_detail", args=[adj.pk]))
        self.assertEqual(adj.status, AdjustmentRequestStatus.PENDING)
        # Stock has NOT changed yet!
        self.assertEqual(item.stock, Decimal("10"))

        # Storekeeper cannot approve own adjustment
        self.assertEqual(
            self.client.post(reverse("inventory:adjustment_detail", args=[adj.pk]), {"decision": "approve"}).status_code,
            403,
        )

        # CEO approves -> ADJUSTMENT document posted and stock becomes 7
        self.client.force_login(self.ceo)
        self.client.post(reverse("inventory:adjustment_detail", args=[adj.pk]), {
            "decision": "approve",
            "review_note": "مورد تأیید است",
        })
        adj.refresh_from_db()
        self.assertEqual(adj.status, AdjustmentRequestStatus.APPROVED)
        self.assertIsNotNone(adj.document_id)
        self.assertEqual(adj.document.status, DocumentStatus.POSTED)
        self.assertEqual(ItemBalance.objects.get(item=item).quantity, Decimal("7"))

    def test_finance_holdings_and_storekeeper_inbox_stage_filters(self):
        # Finance can open holdings page without 403
        self.client.force_login(self.finance)
        self.assertEqual(self.client.get(reverse("inventory:holdings")).status_code, 200)

        # Storekeeper inbox stage filters work
        self.client.force_login(self.emp)
        self.client.post(reverse("inventory:request_create"), request_payload(["تست فیلتر"], self.project.pk, self.task.pk))
        self.client.force_login(self.keeper)
        r_new = self.client.get(reverse("inventory:requests_new") + "?stage=new")
        self.assertContains(r_new, "تست فیلتر")
        r_fin = self.client.get(reverse("inventory:requests_new") + "?stage=finance")
        self.assertNotContains(r_fin, "تست فیلتر")
