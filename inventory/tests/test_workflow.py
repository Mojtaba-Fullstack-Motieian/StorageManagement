from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import shutil
import tempfile
from threading import Barrier
from struct import pack
from zlib import compress, crc32

from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import close_old_connections, connection
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Role, User
from inventory.models import ApprovalPolicy, AuditEvent, Category, Document, DocumentType, GoodsRequest, Item, ItemClass, ItemImage, Notification, Project, RequestCase, RequestStatus as State, Task, Unit
from inventory.services import PostingError, post_document
from inventory.workflow import process
from .factories import add_serial_in_line, make_bulk_item, make_category, make_serial_item, make_specialized_item, new_document, stock_up


def png(pixel=b"\x00\x00\x00\xff"):
    def chunk(kind, data):
        return pack(">I", len(data)) + kind + data + pack(">I", crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", compress(b"\x00" + pixel)) + chunk(b"IEND", b""))


def request_payload(names, project_id, task_id):
    data = {
        "lines-TOTAL_FORMS": len(names), "lines-INITIAL_FORMS": 0, "explanation": "توضیح کلی",
        "project": project_id, "task": task_id,
    }
    for index, name in enumerate(names):
        data.update({f"lines-{index}-description": name, f"lines-{index}-requested_quantity": "2",
                     f"lines-{index}-requested_unit": "عدد", f"lines-{index}-purpose": "loan",
                     f"lines-{index}-needed_to": "1405/10/05"})
    return data


class WorkflowFixtures:
    def bootstrap(self):
        self.finance = User.objects.create(username="finance", role=Role.FINANCE, signature_png=png())
        self.keeper = User.objects.create(username="keeper", role=Role.STOREKEEPER)
        self.middle = User.objects.create(username="middle", role=Role.MIDDLE)
        self.ceo = User.objects.create(username="ceo", role=Role.CEO)
        self.employee = User.objects.create(username="employee", role=Role.EMPLOYEE, supervisor=self.middle)
        self.project = Project.objects.create(code="PRJ-1", name="پروژه نمونه", created_by=self.ceo)
        self.task = Task.objects.create(project=self.project, name="تسک نمونه", created_by=self.middle)
        self.category = make_category()
        self.item = make_bulk_item()
        self.item.consumable = False
        self.item.project_related = False
        self.item.approval_policy = ApprovalPolicy.NONE
        self.item.category = self.category
        self.item.save()

    def new(self, policy=ApprovalPolicy.NONE, purchase=False, quantity=1):
        self.item.approval_policy = policy
        self.item.save()
        req = GoodsRequest.objects.create(requester=self.employee, description="قطعه", requested_quantity=quantity, quantity=quantity)
        if purchase:
            process(req.pk, self.keeper, "match", {"item": make_bulk_item(code="EMPTY")})
            req.refresh_from_db()
            process(req.pk, self.employee, "confirm_spec", {})
            req.refresh_from_db()
            self.price(req)
            req.refresh_from_db()
        else:
            stock_up(self.item, quantity, self.keeper)
            process(req.pk, self.keeper, "match", {"item": self.item})
            self.accept_stock_proposal(req)
        req.refresh_from_db()
        return req

    def price(self, req):
        process(req.pk, self.keeper, "submit_finance_price", {
            "estimated_price_toman": 10000, "vendor_name": "فروشنده", "payment_method": "سایر",
        })
        req.refresh_from_db()

    def accept_stock_proposal(self, req):
        process(req.pk, req.requester, "confirm_spec", {})
        process(req.pk, self.keeper, "send_approvals", {})
        req.refresh_from_db()

    def decide(self, req, actor):
        process(req.pk, actor, "approve", {"revision": req.revision})
        req.refresh_from_db()


class WorkflowTests(WorkflowFixtures, TestCase):
    def setUp(self):
        self.bootstrap()

    def test_create_request_ignores_empty_and_deleted_lines(self):
        self.employee.signature_png = png()
        self.employee.save(update_fields=["signature_png"])
        self.client.force_login(self.employee)
        payload = request_payload(["پیچ", "مهره", "قطعه حذف‌شده"], self.project.pk, self.task.pk)
        payload["lines-TOTAL_FORMS"] = 4
        payload["lines-2-DELETE"] = "on"
        response = self.client.post(reverse("inventory:request_create"), payload)
        self.assertEqual(response.status_code, 302)
        case = RequestCase.objects.get()
        self.assertEqual(list(case.lines.order_by("position").values_list("position", "description")),
                         [(1, "پیچ"), (2, "مهره")])
        self.assertEqual(AuditEvent.objects.filter(goods_request__case=case, kind="requested").count(), 2)

    def test_create_request_rejects_empty_and_incomplete_lines(self):
        self.employee.signature_png = png()
        self.employee.save(update_fields=["signature_png"])
        self.client.force_login(self.employee)
        url = reverse("inventory:request_create")
        empty = {"lines-TOTAL_FORMS": 2, "lines-INITIAL_FORMS": 0}
        self.assertEqual(self.client.post(url, empty).status_code, 200)
        self.assertFalse(RequestCase.objects.exists())
        incomplete = request_payload(["پیچ"], self.project.pk, self.task.pk)
        incomplete["lines-0-requested_quantity"] = ""
        self.assertEqual(self.client.post(url, incomplete).status_code, 200)
        self.assertFalse(RequestCase.objects.exists())

    def test_print_includes_linked_item_and_delivered_serials(self):
        for actor in (self.employee, self.middle, self.ceo, self.keeper):
            actor.signature_png = png()
            actor.save(update_fields=["signature_png"])
        item = make_serial_item(name="موتور تک‌قطعه‌ای")
        item.consumable = item.project_related = False
        item.approval_policy = ApprovalPolicy.BOTH
        item.save()
        receipt = new_document(DocumentType.RECEIPT, self.keeper)
        add_serial_in_line(receipt, item, ["SERIAL-100", "SERIAL-200", "SERIAL-300"])
        post_document(receipt.pk, self.keeper)
        case = RequestCase.objects.create(requester=self.employee)
        req = GoodsRequest.objects.create(case=case, requester=self.employee, description="موتور درخواستی",
                                          requested_quantity=3, quantity=3)
        process(req.pk, self.keeper, "match", {"item": item})
        self.accept_stock_proposal(req)
        self.decide(req, self.middle)
        self.decide(req, self.ceo)
        print_url = reverse("inventory:request_print", args=[case.pk])
        self.client.force_login(self.employee)
        before = self.client.get(print_url)
        self.assertContains(before, "موتور تک‌قطعه‌ای")
        self.assertContains(before, "پس از تحویل ثبت می‌شود")
        self.assertNotContains(before, "SERIAL-100")
        self.assertNotContains(before, "تحویل‌شده:")
        self.client.force_login(self.keeper)
        form_page = self.client.get(reverse("inventory:request_line", args=[req.pk]))
        self.assertContains(form_page, "SERIAL-100")
        self.assertContains(form_page, 'type="checkbox"')
        process(req.pk, self.keeper, "deliver", {"units": list(item.units.order_by("pk"))})
        GoodsRequest.objects.filter(pk=req.pk).update(quantity=9)
        for actor in (self.employee, self.middle, self.ceo, self.keeper):
            self.client.force_login(actor)
            printed = self.client.get(print_url)
            self.assertContains(printed, "موتور تک‌قطعه‌ای")
            self.assertContains(printed, "SERIAL-100")
            self.assertContains(printed, "SERIAL-200")
            self.assertContains(printed, "SERIAL-300", count=1)
            self.assertContains(printed, "فهرست کامل در پیوست")
            self.assertContains(printed, "تحویل‌شده:</span> <strong>3</strong>")
        outsider = User.objects.create(username="other_employee", role=Role.EMPLOYEE)
        self.client.force_login(outsider)
        self.assertEqual(self.client.get(print_url).status_code, 404)

    def test_manager_can_approve_request_with_system_history(self):
        req = self.new(ApprovalPolicy.BOTH)
        req.case = RequestCase.objects.create(requester=self.employee)
        req.save(update_fields=["case"])
        self.middle.signature_png = png()
        self.middle.save(update_fields=["signature_png"])
        AuditEvent.objects.create(actor=None, kind="route_recovered", record=f"REQ-{req.case_id}",
                                  goods_request=req, visible=True, details={"after": State.MIDDLE})
        self.client.force_login(self.middle)
        url = reverse("inventory:request_line", args=[req.pk])
        response = self.client.get(url)
        self.assertContains(response, "سامانه")
        self.assertContains(response, "تأیید")
        response = self.client.post(url, {"action": "approve", "revision": req.revision})
        self.assertEqual(response.status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.status, State.CEO)
        self.assertTrue(Notification.objects.filter(recipient=self.ceo, event__goods_request=req,
                                                    event__kind="approve").exists())

    def test_incomplete_item_can_be_routed_to_middle_manager(self):
        stock_up(self.item, 1, self.keeper)
        self.item.consumable = None
        self.item.project_related = None
        self.item.approval_policy = ApprovalPolicy.MIDDLE
        self.item.save()
        req = GoodsRequest.objects.create(requester=self.employee, description="کالای قدیمی",
                                          requested_quantity=1, quantity=1)
        self.client.force_login(self.keeper)
        url = reverse("inventory:request_line", args=[req.pk])
        response = self.client.post(url, {"action": "review", "decision": "match", "item": self.item.pk,
                                          "middle": self.middle.pk})
        self.assertEqual(response.status_code, 302)
        self.accept_stock_proposal(req)
        self.assertEqual((req.status, req.middle_id), (State.MIDDLE, self.middle.pk))
        self.assertTrue(Notification.objects.filter(recipient=self.middle, event__goods_request=req).exists())
        self.client.force_login(self.middle)
        self.assertContains(self.client.get(reverse("inventory:requests_approvals")), f"REQ-{req.pk}")
        self.decide(req, self.middle)
        self.client.force_login(self.keeper)
        self.assertContains(self.client.get(url), "مشخصات کالای مرتبط")
        response = self.client.post(url, {"action": "deliver"})
        self.assertContains(response, "پیش از تحویل، مشخصات")
        req.refresh_from_db()
        self.assertEqual(req.status, State.READY)

    def test_specialized_item_requires_requester_confirmation(self):
        for actor in (self.employee, self.middle, self.ceo, self.keeper):
            actor.signature_png = png()
            actor.save(update_fields=["signature_png"])
        item = make_specialized_item(code="SPEC-1", specifications="ولتاژ ۲۲۰ ولت، توان ۱.۵ کیلووات")
        item.consumable = item.project_related = False
        item.approval_policy = ApprovalPolicy.BOTH
        item.category = self.category
        item.save()
        case = RequestCase.objects.create(requester=self.employee)
        req = GoodsRequest.objects.create(case=case, requester=self.employee, description="موتور",
                                          requested_quantity=1, quantity=1)
        stock_up(item, 1, self.keeper)
        process(req.pk, self.keeper, "match", {"item": item, "policy": ApprovalPolicy.BOTH})
        req.refresh_from_db()
        self.assertEqual(req.status, State.SPEC_REVIEW)
        self.assertEqual(req.spec_text, "ولتاژ ۲۲۰ ولت، توان ۱.۵ کیلووات")
        self.client.force_login(self.employee)
        page = self.client.get(reverse("inventory:request_line", args=[req.pk]))
        self.assertContains(page, "ولتاژ ۲۲۰ ولت")
        self.assertContains(page, "تأیید مشخصات ارسال‌شده توسط انبار")
        with self.assertRaises(ValidationError):
            process(req.pk, self.keeper, "send_approvals", {})
        process(req.pk, self.employee, "reject_spec", {"requester_note": "توان ۳ کیلووات لازم است"})
        req.refresh_from_db()
        self.assertEqual((req.status, req.requester_note), (State.SPEC_REJECTED, "توان ۳ کیلووات لازم است"))
        other = make_specialized_item(code="SPEC-2", specifications="توان ۳ کیلووات")
        other.consumable = other.project_related = False
        other.approval_policy = ApprovalPolicy.BOTH
        other.category = self.category
        other.save()
        stock_up(other, 1, self.keeper)
        process(req.pk, self.keeper, "match", {"item": other})
        req.refresh_from_db()
        self.assertEqual((req.status, req.item_id), (State.SPEC_REVIEW, other.pk))
        process(req.pk, self.employee, "confirm_spec", {})
        req.refresh_from_db()
        self.assertEqual(req.status, State.SPEC_CONFIRMED)
        process(req.pk, self.keeper, "send_approvals", {})
        req.refresh_from_db()
        self.assertEqual(req.status, State.MIDDLE)
        self.decide(req, self.middle)
        self.assertEqual(req.status, State.CEO)
        self.decide(req, self.ceo)
        self.assertEqual(req.status, State.READY)
        print_url = reverse("inventory:request_print", args=[case.pk])
        self.assertNotContains(self.client.get(print_url), "سابقه تبادل مشخصات")
        printed = self.client.get(print_url, {"details": "1"})
        self.assertContains(printed, "سابقه تبادل مشخصات")
        self.assertContains(printed, "توان ۳ کیلووات")
        self.assertContains(printed, "توان ۳ کیلووات لازم است")
        self.assertContains(printed, "تأیید متقاضی")

    def test_general_item_returns_to_requester_before_manager_and_remains_in_inbox(self):
        stock_up(self.item, 1, self.keeper)
        self.item.approval_policy = ApprovalPolicy.MIDDLE
        self.item.save()
        req = GoodsRequest.objects.create(requester=self.employee, description="پیچ",
                                          requested_quantity=1, quantity=1)
        untouched = GoodsRequest.objects.create(requester=self.employee, description="درخواست تازه",
                                                 requested_quantity=1, quantity=1)
        url = reverse("inventory:request_line", args=[req.pk])
        inbox = reverse("inventory:requests_new")
        self.client.force_login(self.keeper)
        response = self.client.post(url, {"action": "review", "decision": "match", "item": self.item.pk})
        self.assertEqual(response.status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.status, State.SPEC_REVIEW)
        self.assertTrue(Notification.objects.filter(recipient=self.employee, event__goods_request=req).exists())
        self.assertFalse(Notification.objects.filter(recipient=self.middle, event__goods_request=req).exists())
        self.assertEqual(self.client.post(url, {"action": "send_approvals"}).status_code, 403)
        self.assertContains(self.client.get(inbox), req.description)
        responded = self.client.get(inbox, {"stage": "responded"})
        self.assertEqual(responded.context["rows"], [req])
        self.assertNotIn(untouched, responded.context["rows"])
        self.assertRedirects(
            self.client.post(reverse("inventory:request_chat_send", args=[req.pk]), {"message": "پیام انبار"}),
            f"{url}#requester-chat",
        )
        self.client.force_login(self.employee)
        review_page = self.client.get(url)
        self.assertContains(review_page, self.item.internal_code)
        self.assertContains(review_page, "پیام انبار")
        self.assertEqual(self.client.post(url, {"action": "confirm_spec", "revision": req.revision}).status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.status, State.SPEC_CONFIRMED)
        self.client.force_login(self.keeper)
        self.assertEqual(self.client.post(url, {"action": "send_approvals"}).status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.status, State.MIDDLE)
        self.assertEqual(self.client.get(inbox, {"stage": "responded"}).context["rows"], [req])

    def test_nested_categories_and_review_filter(self):
        self.client.force_login(self.keeper)
        parent = self.category
        for name in ("برقی", "دریل", "شارژی"):
            response = self.client.post(reverse("inventory:categories"), {
                "name": name, "parent": parent.pk, "is_active": "on",
            })
            self.assertEqual(response.status_code, 302)
            parent = Category.objects.get(name=name, parent=parent)
        response = self.client.post(reverse("inventory:category_edit", args=[self.category.pk]), {
            "name": self.category.name, "parent": parent.pk, "is_active": "on",
        })
        self.assertIn("parent", response.context["form"].errors)
        self.category.refresh_from_db()
        self.assertIsNone(self.category.parent_id)
        req = GoodsRequest.objects.create(requester=self.employee, description="دریل",
                                          requested_quantity=1, quantity=1)
        url = reverse("inventory:request_line", args=[req.pk])
        response = self.client.get(url)
        self.assertContains(response, "review-categories")
        self.assertEqual(response.context["item_categories"][self.item.pk], self.category.pk)
        self.client.force_login(self.employee)
        self.assertNotContains(self.client.get(url), "review-categories")

    def test_categories_are_managed_by_storekeeper(self):
        self.client.force_login(self.keeper)
        response = self.client.post(reverse("inventory:categories"), {"name": "ابزار برقی", "is_active": "on"})
        self.assertEqual(response.status_code, 302)
        category = Category.objects.get(name="ابزار برقی")
        self.assertEqual(category.created_by, self.keeper)
        self.assertContains(self.client.get(reverse("inventory:category_edit", args=[category.pk])), "ابزار برقی")
        for actor in (self.employee, self.middle, self.ceo):
            self.client.force_login(actor)
            self.assertEqual(self.client.get(reverse("inventory:categories")).status_code, 403)
            self.assertEqual(self.client.post(reverse("inventory:categories"), {"name": "ممنوع"}).status_code, 403)

    def test_nested_category_choices_on_item_and_parent_forms(self):
        self.client.force_login(self.keeper)
        child = Category.objects.create(name="ابزار دستی", parent=self.category)
        leaf = Category.objects.create(name="آچار", parent=child)
        self.category.is_active = False
        self.category.save(update_fields=["is_active"])
        self.item.category = leaf
        self.item.save(update_fields=["category"])

        for url in (reverse("inventory:item_create"), reverse("inventory:item_edit", args=[self.item.pk])):
            response = self.client.get(url)
            self.assertContains(response, "item-category")
            self.assertCountEqual(
                [row["id"] for row in response.context["category_tree"]],
                [self.category.pk, child.pk, leaf.pk],
            )
        response = self.client.get(reverse("inventory:item_edit", args=[self.item.pk]))
        self.assertEqual(response.context["form"]["category"].value(), leaf.pk)
        self.assertNotIn(self.category, response.context["form"].fields["category"].queryset)

        response = self.client.get(reverse("inventory:category_edit", args=[self.category.pk]))
        self.assertContains(response, "parent-category")
        self.assertFalse(response.context["category_tree"])
        response = self.client.get(reverse("inventory:category_edit", args=[leaf.pk]))
        self.assertEqual(response.context["form"]["parent"].value(), child.pk)
        self.assertCountEqual(
            [row["id"] for row in response.context["category_tree"]],
            [self.category.pk, child.pk],
        )

    def test_item_form_sets_serial_and_requires_specs_for_specialized(self):
        self.client.force_login(self.keeper)
        base = {"name": "کالای تخصصی جدید", "internal_code": "TS-1", "unit": "pcs", "tracking_mode": "bulk",
                "consumable": "0", "project_related": "0", "approval_policy": "none",
                "category": self.category.pk, "item_class": "specialized"}
        self.assertContains(self.client.post(reverse("inventory:item_create"), base), "مشخصات کامل کالا")
        base["specifications"] = "مشخصات دقیق کالای تخصصی"
        response = self.client.post(reverse("inventory:item_create"), {**base, "manufacturer_model_code": "   "})
        self.assertFormError(response.context["form"], "manufacturer_model_code", "برای کالای تخصصی، کد مدل سازنده الزامی است.")
        base["manufacturer_model_code"] = " MODEL-123 "
        self.assertEqual(self.client.post(reverse("inventory:item_create"), base).status_code, 302)
        item = Item.objects.get(internal_code="TS-1")
        self.assertEqual(item.item_class, ItemClass.SPECIALIZED)
        self.assertEqual(item.category, self.category)
        self.assertTrue(item.serial_number.startswith("ITM-"))
        self.assertEqual(item.specifications, "مشخصات دقیق کالای تخصصی")
        self.assertEqual(item.manufacturer_model_code, "MODEL-123")
        edit_url = reverse("inventory:item_edit", args=[item.pk])
        response = self.client.post(edit_url, {**base, "manufacturer_model_code": ""})
        self.assertFormError(response.context["form"], "manufacturer_model_code", "برای کالای تخصصی، کد مدل سازنده الزامی است.")
        item.refresh_from_db()
        self.assertEqual(item.manufacturer_model_code, "MODEL-123")
        base.update(internal_code="GENERAL-1", item_class="general", manufacturer_model_code="", specifications="")
        self.assertEqual(self.client.post(reverse("inventory:item_create"), base).status_code, 302)

    def test_item_create_without_active_categories_shows_management_link(self):
        self.client.force_login(self.keeper)
        Category.objects.update(is_active=False)
        response = self.client.get(reverse("inventory:item_create"))
        self.assertContains(response, "دسته‌بندی فعالی وجود ندارد")
        self.assertContains(response, reverse("inventory:categories"))
        self.assertContains(response, "دسته‌بندی کالا")

    def test_item_create_shows_missing_category_error(self):
        self.client.force_login(self.keeper)
        response = self.client.post(reverse("inventory:item_create"), {
            "name": "کالای جدید", "internal_code": "NO-CATEGORY", "unit": "pcs",
            "tracking_mode": "bulk", "consumable": "0", "project_related": "0",
            "approval_policy": "none", "item_class": "general",
        })
        self.assertFormError(response.context["form"], "category", "دسته‌بندی کالا را انتخاب کنید.")
        self.assertContains(response, 'data-category-error hidden class="field has-error"')

    def test_missing_approver_reports_unsent_request(self):
        stock_up(self.item, 1, self.keeper)
        self.ceo.is_active = False
        self.ceo.save(update_fields=["is_active"])
        self.employee.supervisor = None
        self.employee.save(update_fields=["supervisor"])
        self.item.approval_policy = ApprovalPolicy.MIDDLE
        self.item.save()
        req = GoodsRequest.objects.create(requester=self.employee, description="قطعه",
                                          requested_quantity=1, quantity=1)
        self.client.force_login(self.keeper)
        response = self.client.post(reverse("inventory:request_line", args=[req.pk]),
                                    {"action": "review", "decision": "match", "item": self.item.pk})
        self.assertEqual(response.status_code, 302)
        process(req.pk, self.employee, "confirm_spec", {})
        response = self.client.post(reverse("inventory:request_line", args=[req.pk]),
                                    {"action": "send_approvals"}, follow=True)
        self.assertContains(response, "به مدیر میانی ارسال نشد")
        req.refresh_from_db()
        self.assertEqual(req.status, State.ROUTE)
        self.assertFalse(Notification.objects.filter(recipient=self.middle, event__goods_request=req).exists())

    def test_approval_path_comes_from_item_not_storekeeper(self):
        self.client.force_login(self.keeper)
        for policy in (ApprovalPolicy.MIDDLE, ApprovalPolicy.BOTH):
            stock_up(self.item, 1, self.keeper)
            self.item.approval_policy = policy
            self.item.save()
            req = GoodsRequest.objects.create(requester=self.employee, description="قطعه",
                                              requested_quantity=1, quantity=1)
            url = reverse("inventory:request_line", args=[req.pk])
            response = self.client.get(url)
            # انباردار نباید گزینهٔ انتخاب مجوز را ببیند؛ از خود کالا خوانده می‌شود.
            self.assertNotContains(response, "امضاهای لازم برای بازبینی مدیر")
            response = self.client.post(url, {"action": "review", "decision": "match", "item": self.item.pk})
            self.assertEqual(response.status_code, 302)
            self.accept_stock_proposal(req)
            self.assertEqual(req.policy, policy)
            self.assertEqual(req.status, State.MIDDLE)
            self.decide(req, self.middle)
            if policy == ApprovalPolicy.BOTH:
                self.assertEqual(req.status, State.CEO)
                self.decide(req, self.ceo)
            self.assertEqual(req.status, State.READY)
            process(req.pk, self.keeper, "deliver", {})
            req.refresh_from_db()
            self.assertEqual(req.status, State.DELIVERED)

    def test_purchase_requires_a_proposal_before_approval(self):
        req = GoodsRequest.objects.create(requester=self.employee, description="قطعه",
                                          requested_quantity=1, quantity=1)
        url = reverse("inventory:request_line", args=[req.pk])
        self.client.force_login(self.keeper)
        response = self.client.get(url)
        self.assertContains(response, 'name="action" value="review"', count=1)
        self.assertNotContains(response, 'name="action" value="purchase"')
        self.assertContains(response, 'name="decision"', count=1)
        response = self.client.post(url, {"action": "review", "decision": ["match", "purchase"],
                                          "item": self.item.pk, "policy": ApprovalPolicy.MIDDLE, "reason": "خرید"})
        self.assertEqual(response.status_code, 200)
        req.refresh_from_db()
        self.assertEqual(req.status, State.NEW)
        response = self.client.post(url, {"action": "review", "decision": "purchase",
                                          "policy": ApprovalPolicy.MIDDLE, "reason": "خرید"})
        self.assertEqual(response.status_code, 200)
        req.refresh_from_db()
        self.assertEqual(req.status, State.NEW)
        self.assertEqual(self.client.post(url, {"action": "review", "item": self.item.pk}).status_code, 302)
        req.refresh_from_db()
        self.assertTrue(req.purchase)
        self.assertEqual(req.policy, ApprovalPolicy.BOTH)
        self.assertEqual((req.status, req.spec_round), (State.SPEC_REVIEW, 1))
        process(req.pk, self.employee, "reject_spec", {"requester_note": "مشخصات متفاوت"})
        req.refresh_from_db()
        self.assertEqual(req.status, State.SPEC_REJECTED)
        self.assertEqual(req.requester_note, "مشخصات متفاوت")
        process(req.pk, self.keeper, "match", {"item": self.item})
        req.refresh_from_db()
        self.assertEqual(req.status, State.SPEC_REVIEW)
        process(req.pk, self.employee, "confirm_spec", {})
        req.refresh_from_db()
        self.assertEqual(req.status, State.SPEC_CONFIRMED)
        self.price(req)
        req.refresh_from_db()
        self.assertEqual((req.policy, req.status), (ApprovalPolicy.BOTH, State.MIDDLE))
        self.decide(req, self.middle)
        self.assertEqual(req.status, State.CEO)
        self.decide(req, self.ceo)
        self.assertEqual(req.status, State.FINANCE_CHAT)

        other = GoodsRequest.objects.create(requester=self.employee, description="خرید",
                                           requested_quantity=2, quantity=2)
        process(other.pk, self.keeper, "purchase", {"reason": "خرید", "policy": ApprovalPolicy.MIDDLE,
                                                   "item": self.item, "quantity": 1})
        other.refresh_from_db()
        self.assertEqual((other.policy, other.item_id, other.quantity), (ApprovalPolicy.BOTH, self.item.pk, 1))
        self.assertEqual(other.status, State.SPEC_REVIEW)

    def test_all_policy_paths(self):
        self.assertEqual(self.new().status, State.READY)
        req = self.new(ApprovalPolicy.MIDDLE)
        self.assertEqual(req.status, State.MIDDLE)
        self.decide(req, self.middle)
        self.assertEqual(req.status, State.READY)
        req = self.new(ApprovalPolicy.BOTH)
        self.decide(req, self.middle)
        self.assertEqual(req.status, State.CEO)
        self.decide(req, self.ceo)
        self.assertEqual(req.status, State.READY)
        req = self.new(purchase=True)
        self.decide(req, self.middle)
        self.assertEqual(req.status, State.CEO)
        self.decide(req, self.ceo)
        self.assertEqual(req.status, State.FINANCE_CHAT)
        self.assertFalse(Document.objects.filter(doc_type=DocumentType.ISSUE).exists())

    def test_decisions_and_issue_require_authorization(self):
        req = self.new(ApprovalPolicy.BOTH)
        for actor in (self.employee, self.ceo, self.keeper):
            with self.assertRaises(PermissionDenied):
                self.decide(req, actor)
        with self.assertRaises(ValidationError):
            process(req.pk, self.middle, "reject", {"revision": req.revision})
        direct = new_document(DocumentType.ISSUE, self.keeper)
        with self.assertRaises(PermissionDenied):
            post_document(direct.pk, self.keeper)
        with self.assertRaises(PermissionDenied):
            process(req.pk, self.ceo, "deliver", {})

    def test_stock_and_reports_are_private(self):
        for actor in (self.employee, self.middle):
            self.client.force_login(actor)
            for name, args in (("report_stock", []), ("report_movements", []), ("item_detail", [self.item.pk]), ("item_units_api", [self.item.pk]), ("document_list", []), ("events", [])):
                self.assertEqual(self.client.get(reverse("inventory:" + name, args=args), {"csv": 1}).status_code, 403)
            self.assertEqual(self.client.post(reverse("inventory:projects"), {"name": "ممنوع"}).status_code, 403)
        self.client.force_login(self.keeper)
        self.assertEqual(self.client.post(reverse("inventory:projects"), {"name": "ممنوع"}).status_code, 403)
        self.assertEqual(self.client.get(reverse("inventory:events"), {"csv": 1}).status_code, 403)

    def test_deactivation_preserves_history_and_reassignment_restarts(self):
        req = self.new(ApprovalPolicy.BOTH)
        self.decide(req, self.middle)
        replacement = User.objects.create(username="other", role=Role.MIDDLE)
        for actor, action in ((self.ceo, "start"), (self.finance, "approve"), (self.keeper, "approve")):
            self.client.force_login(actor)
            self.assertEqual(self.client.post(reverse("inventory:clearances"), {"employee": self.middle.pk, "action": action}).status_code, 302)
        self.client.force_login(self.ceo)
        response = self.client.post(reverse("accounts:user_edit", args=[self.middle.pk]), {"username": self.middle.username})
        self.assertEqual(response.status_code, 302)
        self.middle.refresh_from_db()
        self.assertFalse(self.middle.is_active)
        self.assertNotContains(self.client.get(reverse("inventory:requests_approvals")), f"REQ-{req.pk}")
        data = {"middle": replacement, "reason": "تغییر مسئول", "policy": ApprovalPolicy.BOTH}
        with self.assertRaises(PermissionDenied):
            process(req.pk, self.ceo, "refer", data)
        self.client.force_login(self.keeper)
        self.assertContains(self.client.get(reverse("inventory:requests_new")), f"REQ-{req.pk}")
        detail_page = self.client.get(reverse("inventory:request_detail", args=[req.pk]))
        self.assertContains(detail_page, "ارجاع مجدد به تأییدکننده")
        self.assertNotContains(detail_page, "تعیین مسیر بررسی یا خرید")
        process(req.pk, self.keeper, "refer", data)
        req.refresh_from_db()
        self.assertEqual(req.status, State.MIDDLE)
        self.assertEqual(req.middle, replacement)
        self.assertTrue(AuditEvent.objects.filter(goods_request=req, kind="approve", actor=self.middle).exists())
        self.assertTrue(AuditEvent.objects.filter(goods_request=req, kind="referred").exists())
        self.assertContains(self.client.get(reverse("inventory:request_detail", args=[req.pk])), "تاریخچه")

    def test_delivery_atomicity_and_policy_refresh(self):
        req = self.new(quantity=2)
        process(req.pk, self.keeper, "release_reservation", {"reason": "آزمایش"})
        other = GoodsRequest.objects.create(requester=self.employee, description="رزرو دیگر", requested_quantity=1, quantity=1)
        process(other.pk, self.keeper, "match", {"item": self.item})
        with self.assertRaises(PostingError):
            process(req.pk, self.keeper, "deliver", {})
        process(other.pk, self.employee, "cancel_request", {"reason": "لغو"})
        process(req.pk, self.keeper, "renew_reservation", {})
        self.assertFalse(Document.objects.filter(goods_request=req).exists())
        req.refresh_from_db()
        self.assertEqual(req.status, State.READY)
        self.item.approval_policy = ApprovalPolicy.MIDDLE
        self.item.policy_version += 1
        self.item.save()
        self.assertFalse(process(req.pk, self.keeper, "deliver", {}))
        req.refresh_from_db()
        self.assertEqual(req.status, State.ROUTE)
        process(req.pk, self.keeper, "refer", {"middle": self.middle, "reason": "بازبینی", "policy": ApprovalPolicy.MIDDLE})
        req.refresh_from_db()
        self.decide(req, self.middle)
        process(req.pk, self.keeper, "deliver", {})
        with self.assertRaises(ValidationError):
            process(req.pk, self.keeper, "deliver", {})
        self.assertEqual(Document.objects.filter(goods_request=req).count(), 1)
        self.item.refresh_from_db()
        self.assertEqual(self.item.stock, 0)

    def test_event_export_includes_only_requested_datetime_window(self):
        included = AuditEvent.objects.create(actor=self.ceo, kind="included", record="REQ-100")
        excluded = AuditEvent.objects.create(kind="excluded", record="REQ-200")
        from datetime import timedelta
        AuditEvent.objects.filter(pk=excluded.pk).update(at=included.at - timedelta(days=1))
        self.client.force_login(self.ceo)
        start = timezone.localtime(included.at - timedelta(minutes=1)).isoformat()
        end = timezone.localtime(included.at + timedelta(minutes=1)).isoformat()
        response = self.client.get(reverse("inventory:events"), {"start": start, "end": end, "csv": 1})
        self.assertTrue(response.content.startswith(b"\xef\xbb\xbf"))
        self.assertContains(response, "REQ-100")
        self.assertNotContains(response, "REQ-200")

    def test_request_and_item_forms(self):
        self.client.force_login(self.employee)
        self.employee.signature_png = png()
        self.employee.save(update_fields=["signature_png"])
        request_url = reverse("inventory:request_create")
        self.assertContains(self.client.get(request_url), 'name="lines-0-description"')
        response = self.client.post(request_url, request_payload(["پیچ", "مهره"], self.project.pk, self.task.pk))
        self.assertEqual(response.status_code, 302)
        saved_request = self.client.get(response.url)
        self.assertContains(saved_request, "پیچ")
        self.assertContains(saved_request, "مهره")
        self.client.force_login(self.keeper)
        first_line = GoodsRequest.objects.get(position=1)
        self.assertContains(self.client.get(reverse("inventory:request_line", args=[first_line.pk])), "ارسال پیشنهاد برای تأیید متقاضی")
        form_data = {"name": "کالای جدید", "internal_code": "NEW", "unit": "pcs", "tracking_mode": "bulk", "consumable": "0", "project_related": "1", "approval_policy": "none", "category": self.category.pk, "item_class": "general"}
        self.assertContains(self.client.post(reverse("inventory:item_create"), form_data), "پروژه را انتخاب کنید")
        form_data["project_related"] = "0"
        self.assertEqual(self.client.post(reverse("inventory:item_create"), form_data).status_code, 302)
        item = Item.objects.get(internal_code="NEW")
        self.assertTrue(item.serial_number.startswith("ITM-"))
        edit_url = reverse("inventory:item_edit", args=[item.pk])
        self.assertContains(self.client.get(edit_url), "کالای جدید")
        form_data.update(name="نام ویرایش‌شده", note="یادداشت تایپ‌شده")
        self.assertEqual(self.client.post(edit_url, form_data).status_code, 302)
        item.refresh_from_db()
        self.assertEqual((item.name, item.note), ("نام ویرایش‌شده", "یادداشت تایپ‌شده"))

    def test_ceo_defines_projects_and_middle_defines_tasks(self):
        self.client.force_login(self.ceo)
        response = self.client.post(reverse("inventory:projects"), {"code": "PRJ-9", "name": "پروژه جدید", "is_active": "on"})
        self.assertEqual(response.status_code, 302)
        project = Project.objects.get(code="PRJ-9")
        self.assertEqual(project.created_by, self.ceo)

        self.client.force_login(self.middle)
        response = self.client.post(reverse("inventory:tasks"), {"project": project.pk, "name": "تسک جدید", "is_active": "on"})
        self.assertEqual(response.status_code, 302)
        task = Task.objects.get(project=project, name="تسک جدید")
        self.assertEqual(task.created_by, self.middle)

        for actor in (self.employee, self.ceo):
            self.client.force_login(actor)
            self.assertEqual(self.client.get(reverse("inventory:tasks")).status_code, 403)
            self.assertEqual(self.client.post(reverse("inventory:tasks"), {"project": project.pk, "name": "ممنوع"}).status_code, 403)

    def test_request_requires_project_and_task(self):
        self.employee.signature_png = png()
        self.employee.save(update_fields=["signature_png"])
        self.client.force_login(self.employee)
        url = reverse("inventory:request_create")
        payload = request_payload(["پیچ"], self.project.pk, self.task.pk)
        payload.pop("project")
        payload.pop("task")
        self.assertEqual(self.client.post(url, payload).status_code, 200)
        self.assertFalse(RequestCase.objects.exists())

        other_project = Project.objects.create(code="PRJ-2", name="پروژه دیگر", created_by=self.ceo)
        other_task = Task.objects.create(project=other_project, name="تسک دیگر", created_by=self.middle)
        self.assertEqual(self.client.post(url, request_payload(["پیچ"], self.project.pk, other_task.pk)).status_code, 200)
        self.assertFalse(RequestCase.objects.exists())

        self.assertEqual(self.client.post(url, request_payload(["پیچ"], self.project.pk, self.task.pk)).status_code, 302)
        case = RequestCase.objects.get()
        self.assertEqual((case.project, case.task), (self.project, self.task))

    def test_print_includes_project_and_task(self):
        self.employee.signature_png = png()
        self.employee.save(update_fields=["signature_png"])
        self.client.force_login(self.employee)
        self.client.post(reverse("inventory:request_create"), request_payload(["پیچ"], self.project.pk, self.task.pk))
        case = RequestCase.objects.get()
        printed = self.client.get(reverse("inventory:request_print", args=[case.pk]))
        self.assertContains(printed, "PRJ-1")
        self.assertContains(printed, "پروژه نمونه")
        self.assertContains(printed, "تسک نمونه")

    def test_three_lines_scoped_print_and_signature_snapshots(self):
        stock_up(self.item, 2, self.keeper)
        for actor, name in ((self.employee, "کاربر نمونه"), (self.middle, "سرپرست نمونه"), (self.ceo, "مدیر نمونه"), (self.keeper, "انباردار نمونه")):
            actor.signature_png = png()
            actor.first_name = name
            actor.save(update_fields=["first_name", "signature_png"])
        self.client.force_login(self.employee)
        self.assertEqual(self.client.post(reverse("inventory:request_create"), request_payload(["قلم فوری", "قلم مردود", "قلم خرید"], self.project.pk, self.task.pk)).status_code, 302)
        case = RequestCase.objects.get()
        ready, reject, purchase = list(case.lines.order_by("position"))
        self.item.approval_policy = ApprovalPolicy.MIDDLE
        self.item.save()
        process(ready.pk, self.keeper, "match", {"item": self.item})
        self.accept_stock_proposal(ready)
        self.decide(ready, self.middle)
        second = make_bulk_item(code="PRIVATE", name="نام داخلی محرمانه")
        second.approval_policy = ApprovalPolicy.MIDDLE
        second.consumable = second.project_related = False
        second.save()
        stock_up(second, 2, self.keeper)
        process(reject.pk, self.keeper, "match", {"item": second, "policy": ApprovalPolicy.MIDDLE})
        self.accept_stock_proposal(reject)
        process(reject.pk, self.middle, "reject", {"revision": reject.revision, "reason": "رد نمونه"})
        process(purchase.pk, self.keeper, "match", {"item": make_bulk_item(code="BUY-3")})
        process(purchase.pk, self.employee, "confirm_spec", {})
        purchase.refresh_from_db()
        self.price(purchase)
        purchase.refresh_from_db()
        self.decide(purchase, self.middle)
        self.decide(purchase, self.ceo)
        process(ready.pk, self.keeper, "deliver", {})
        with self.assertRaises(ValidationError):
            process(ready.pk, self.keeper, "deliver", {})
        url = reverse("inventory:request_print", args=[case.pk])
        limited = self.client.get(url)
        for text in ("قلم فوری", "قلم مردود", "قلم خرید", "سرپرست اجرایی: سرپرست نمونه", "مدیر عامل", "ردیف 3"):
            self.assertContains(limited, text)
        self.assertNotContains(limited, "مدیر نمونه")
        self.assertContains(limited, "نام داخلی محرمانه")
        self.assertNotContains(limited, "شماره سریال")
        self.client.force_login(self.keeper)
        printed = self.client.get(url)
        self.assertContains(printed, "نام داخلی محرمانه")
        self.assertContains(printed, 'class="signature-row"', count=2)
        self.assertContains(printed, 'class="slot"', count=4)
        self.assertContains(printed, "مدیر عامل: مدیر نمونه")
        self.client.force_login(self.middle)
        self.assertContains(self.client.get(url), "قلم فوری")
        old = AuditEvent.objects.filter(goods_request=purchase, actor=self.middle, kind="approve").order_by("pk").first()
        signature_url = reverse("accounts:signature")
        response = self.client.post(signature_url, {"image": SimpleUploadedFile("invalid.png", b"not a PNG")})
        self.assertContains(response, "۱۶۰۰")
        response = self.client.post(signature_url, {"image": SimpleUploadedFile("new.png", png(b"\xff\xff\xff\xff"))})
        self.assertEqual(response.status_code, 302)
        old.refresh_from_db()
        self.assertEqual(bytes(old.signature_png), png())
        outsider = User.objects.create(username="outsider", role=Role.EMPLOYEE)
        self.client.force_login(outsider)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertNotContains(self.client.get(signature_url), "data:image/png")


class ParallelDeliveryTests(WorkflowFixtures, TransactionTestCase):
    def setUp(self):
        if connection.vendor != "postgresql":
            self.skipTest("Requires PostgreSQL row locks")
        self.bootstrap()

    def race(self, ids):
        barrier = Barrier(2)

        def attempt(pk):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                process(pk, self.keeper, "deliver", {})
                return True
            except (PostingError, ValidationError):
                return False
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(attempt, ids)), [False, True])
        self.assertEqual(Document.objects.filter(goods_request__isnull=False).count(), 1)
        self.item.refresh_from_db()
        self.assertEqual(self.item.stock, Decimal(0))

    def test_same_request_in_parallel(self):
        req = self.new()
        self.race([req.pk, req.pk])

    def test_distinct_requests_cannot_oversell_in_parallel(self):
        first = self.new()
        process(first.pk, self.keeper, "release_reservation", {"reason": "انتقال رزرو"})
        second = GoodsRequest.objects.create(requester=self.employee, description="دوم", requested_quantity=1, quantity=1)
        process(second.pk, self.keeper, "match", {"item": self.item})
        self.accept_stock_proposal(second)
        self.race([first.pk, second.pk])


class SplitAndUnitTests(WorkflowFixtures, TestCase):
    @classmethod
    def setUpClass(cls):
        cls._media_dir = tempfile.mkdtemp()
        cls._media_override = override_settings(MEDIA_ROOT=cls._media_dir)
        cls._media_override.enable()
        super().setUpClass()

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        cls._media_override.disable()
        shutil.rmtree(cls._media_dir, ignore_errors=True)

    def setUp(self):
        self.bootstrap()

    def test_specialized_supply_delivers_four_while_six_await_purchase(self):
        for user in (self.keeper, self.employee, self.middle):
            user.signature_png = png()
            user.save(update_fields=["signature_png"])
        item = make_specialized_item(code="SPLIT-4", specifications="مدل شارژی")
        item.approval_policy = ApprovalPolicy.MIDDLE
        item.consumable = item.project_related = False
        item.save()
        stock_up(item, 4, self.keeper)
        case = RequestCase.objects.create(requester=self.employee)
        req = GoodsRequest.objects.create(case=case, requester=self.employee, description="دریل",
                                          requested_quantity=10, quantity=10)
        url = reverse("inventory:request_line", args=[req.pk])
        self.client.force_login(self.keeper)
        self.assertContains(self.client.post(url, {"action": "review", "item": item.pk, "preview_stock": 5}),
                            "سهم انبار تغییر کرد")
        self.assertEqual(self.client.post(url, {"action": "review", "item": item.pk, "preview_stock": 4}).status_code, 302)
        req.refresh_from_db()
        self.assertEqual((req.status, req.quantity, req.shortfall_quantity), (State.SPLIT_REVIEW, 4, 6))
        self.assertEqual(case.lines.count(), 1)
        self.client.force_login(self.employee)
        page = self.client.get(url)
        self.assertContains(page, "مدل شارژی")
        self.assertContains(page, "تأیید پیشنهاد تأمین موجودی و خرید مابقی")
        process(req.pk, self.employee, "confirm_split", {})
        process(req.pk, self.keeper, "send_approvals", {})
        purchase = case.lines.get(purchase=True)
        self.assertEqual((purchase.quantity, purchase.status), (6, State.PURCHASE_MIDDLE))
        req.refresh_from_db()
        self.decide(req, self.middle)
        process(req.pk, self.keeper, "deliver", {})
        req.refresh_from_db()
        purchase.refresh_from_db()
        self.assertEqual((req.status, req.document.lines.get().quantity), (State.DELIVERED, 4))
        self.assertEqual(purchase.status, State.PURCHASE_MIDDLE)
        self.assertEqual(Item.objects.get(pk=item.pk).stock, 0)

    def test_partial_stock_proposes_split_and_managers_approve_separately(self):
        self.item.approval_policy = ApprovalPolicy.MIDDLE
        self.item.save()
        stock_up(self.item, 3, self.keeper)
        req = GoodsRequest.objects.create(
            requester=self.employee, description="پیچ", requested_quantity=10, quantity=10
        )
        process(req.pk, self.keeper, "match", {"item": self.item})
        req.refresh_from_db()
        self.assertEqual(req.status, State.SPLIT_REVIEW)
        self.assertEqual((req.available_quantity, req.shortfall_quantity), (Decimal("3"), Decimal("7")))

        # متقاضی پیشنهاد را رد می‌کند و انباردار دوباره کالا را وصل می‌کند.
        process(req.pk, self.employee, "reject_split", {"requester_note": "مدل دیگری می‌خواهم"})
        req.refresh_from_db()
        self.assertEqual(req.status, State.SPLIT_REJECTED)
        process(req.pk, self.keeper, "match", {"item": self.item})
        req.refresh_from_db()
        self.assertEqual(req.status, State.SPLIT_REVIEW)

        process(req.pk, self.employee, "confirm_split", {})
        req.refresh_from_db()
        self.assertEqual(req.status, State.SPLIT_CONFIRMED)

        process(req.pk, self.keeper, "send_approvals", {})
        req.refresh_from_db()
        self.assertEqual(req.status, State.MIDDLE)
        self.assertEqual(req.quantity, Decimal("3"))
        purchase = GoodsRequest.objects.get(purchase=True, requester=self.employee)
        self.assertEqual((purchase.requested_quantity, purchase.status), (Decimal("7"), State.PURCHASE_MIDDLE))

        # مدیر، قلم موجودی و قلم خرید را جداگانه تأیید می‌کند.
        process(req.pk, self.middle, "approve", {"revision": req.revision})
        req.refresh_from_db()
        self.assertEqual(req.status, State.READY)
        process(purchase.pk, self.middle, "approve", {"revision": purchase.revision})
        purchase.refresh_from_db()
        self.assertEqual(purchase.status, State.FINANCE_PRICING)
        self.price(purchase)
        self.assertEqual((purchase.status, purchase.ceo_id), (State.CEO, self.ceo.pk))
        process(purchase.pk, self.ceo, "approve", {"revision": purchase.revision})
        purchase.refresh_from_db()
        self.assertEqual(purchase.status, State.FINANCE_CHAT)

    def test_request_form_defaults_to_single_line(self):
        self.client.force_login(self.employee)
        response = self.client.get(reverse("inventory:request_create"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="lines-0-description"')
        self.assertNotContains(response, 'name="lines-1-description"')

    def test_storekeeper_cannot_review_request_awaiting_ceo(self):
        req = self.new(ApprovalPolicy.BOTH)
        self.decide(req, self.middle)
        req.refresh_from_db()
        self.assertEqual(req.status, State.CEO)
        self.client.force_login(self.keeper)
        page = self.client.get(reverse("inventory:request_line", args=[req.pk]))
        self.assertNotContains(page, 'name="action" value="review"')
        self.assertNotContains(page, 'name="action" value="purchase"')
        with self.assertRaises(ValidationError):
            process(req.pk, self.keeper, "match", {"item": self.item})
        with self.assertRaises(ValidationError):
            process(req.pk, self.keeper, "purchase", {"reason": "دلیل"})

    def test_item_location_is_storekeeper_only(self):
        self.client.force_login(self.keeper)
        payload = {
            "name": "کالای مکان‌دار", "internal_code": "LOC-1", "unit": "pcs",
            "tracking_mode": "bulk", "consumable": "0", "project_related": "0",
            "approval_policy": "none", "category": self.category.pk,
            "item_class": "general", "location": "قفسه A-12 / Shelf B3",
        }
        self.assertEqual(self.client.post(reverse("inventory:item_create"), payload).status_code, 302)
        item = Item.objects.get(internal_code="LOC-1")
        self.assertEqual(item.location, "قفسه A-12 / Shelf B3")
        self.assertContains(self.client.get(reverse("inventory:item_detail", args=[item.pk])), "Shelf B3")
        self.client.force_login(self.ceo)
        ceo_page = self.client.get(reverse("inventory:item_detail", args=[item.pk]))
        self.assertNotContains(ceo_page, "Shelf B3")
        self.assertNotContains(ceo_page, "مکان کالا")

    def test_request_uses_only_needed_to_and_preserves_older_dates(self):
        self.employee.signature_png = png()
        self.employee.save(update_fields=["signature_png"])
        self.client.force_login(self.employee)
        url = reverse("inventory:request_create")
        payload = request_payload(["پیچ"], self.project.pk, self.task.pk)
        page = self.client.get(url)
        self.assertNotContains(page, 'name="lines-0-needed_from"')
        self.assertContains(page, 'name="lines-0-needed_to"')
        payload["lines-0-needed_to"] = ""
        response = self.client.post(url, payload)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(RequestCase.objects.exists())
        payload["lines-0-needed_to"] = "1405/10/05"
        response = self.client.post(url, payload)
        self.assertEqual(response.status_code, 302)
        req = GoodsRequest.objects.get()
        self.assertIsNone(req.needed_from)
        self.assertIsNotNone(req.needed_to)
        for name, args in (("inventory:request_detail", [req.case_id]),
                           ("inventory:request_line", [req.pk]),
                           ("inventory:request_print", [req.case_id])):
            self.assertContains(self.client.get(reverse(name, args=args)), "1405/10/05")
        req.needed_from = req.needed_to
        req.save(update_fields=["needed_from"])
        for name, args in (("inventory:request_detail", [req.case_id]),
                           ("inventory:request_line", [req.pk]),
                           ("inventory:request_print", [req.case_id])):
            self.assertContains(self.client.get(reverse(name, args=args)), "1405/10/05", count=2)

    def test_integer_unit_rejects_fractional_request_quantity(self):
        self.employee.signature_png = png()
        self.employee.save(update_fields=["signature_png"])
        self.client.force_login(self.employee)
        url = reverse("inventory:request_create")
        payload = request_payload(["پیچ"], self.project.pk, self.task.pk)
        payload["lines-0-requested_quantity"] = "2.5"
        self.assertEqual(self.client.post(url, payload).status_code, 200)
        self.assertFalse(RequestCase.objects.exists())
        payload["lines-0-requested_quantity"] = "3"
        self.assertEqual(self.client.post(url, payload).status_code, 302)
        self.assertEqual(GoodsRequest.objects.get().requested_quantity, Decimal("3"))

    def test_storekeeper_defines_unit_decimal_policy(self):
        self.client.force_login(self.keeper)
        self.client.post(reverse("inventory:units"), {"name": "متر مربع", "is_active": "on", "allow_decimal": "on"})
        self.assertTrue(Unit.objects.get(name="متر مربع").allow_decimal)
        self.client.post(reverse("inventory:units"), {"name": "کارتن", "is_active": "on"})
        self.assertFalse(Unit.objects.get(name="کارتن").allow_decimal)

    def test_integer_unit_blocks_fractional_stock_document(self):
        from inventory.models import DocumentLine
        from inventory.services import collect_draft_errors

        doc = new_document(DocumentType.RECEIPT, self.keeper)
        DocumentLine.objects.create(document=doc, item=self.item, quantity=Decimal("1.5"), position=0)
        errors = collect_draft_errors(doc)
        self.assertTrue(any("عدد صحیح" in error for error in errors))

    def test_item_condition_is_set_by_storekeeper_and_shown_to_requester(self):
        self.client.force_login(self.keeper)
        payload = {
            "name": "کالای دست دوم", "internal_code": "COND-1", "unit": "pcs",
            "tracking_mode": "bulk", "consumable": "0", "project_related": "0",
            "approval_policy": "none", "category": self.category.pk,
            "item_class": "general", "condition": "used", "is_active": "on",
        }
        self.assertEqual(self.client.post(reverse("inventory:item_create"), payload).status_code, 302)
        item = Item.objects.get(internal_code="COND-1")
        stock_up(item, 1, self.keeper)
        self.assertEqual(item.condition, "used")
        req = GoodsRequest.objects.create(
            requester=self.employee, description="کالای دست دوم", requested_quantity=1, quantity=1
        )
        process(req.pk, self.keeper, "match", {"item": item})
        self.client.force_login(self.employee)
        page = self.client.get(reverse("inventory:request_line", args=[req.pk]))
        self.assertContains(page, "دست دوم")

    def test_item_loan_flag_and_source_shown_to_requester(self):
        self.client.force_login(self.keeper)
        payload = {
            "name": "کالای امانی", "internal_code": "LOAN-1", "unit": "pcs",
            "tracking_mode": "bulk", "consumable": "0", "project_related": "0",
            "approval_policy": "none", "category": self.category.pk,
            "item_class": "general", "condition": "new", "is_loan": "on",
            "loan_source": "شرکت پیمانکار الف", "is_active": "on",
        }
        self.assertEqual(self.client.post(reverse("inventory:item_create"), payload).status_code, 302)
        item = Item.objects.get(internal_code="LOAN-1")
        self.assertTrue(item.is_loan)
        self.assertEqual(item.loan_source, "شرکت پیمانکار الف")

        payload.pop("loan_source")
        payload["internal_code"] = "LOAN-2"
        self.assertEqual(self.client.post(reverse("inventory:item_create"), payload).status_code, 200)
        self.assertFalse(Item.objects.filter(internal_code="LOAN-2").exists())
        stock_up(item, 1, self.keeper)

        req = GoodsRequest.objects.create(
            requester=self.employee, description="کالای امانی", requested_quantity=1, quantity=1
        )
        process(req.pk, self.keeper, "match", {"item": item})
        self.client.force_login(self.employee)
        page = self.client.get(reverse("inventory:request_line", args=[req.pk]))
        self.assertContains(page, "امانت از: شرکت پیمانکار الف")

    def test_item_images_are_private_to_storekeeper_and_ceo(self):
        item = make_bulk_item(code="IMG-1", name="کالای عکس‌دار")
        gallery = reverse("inventory:item_images", args=[item.pk])
        upload = reverse("inventory:item_image_upload", args=[item.pk])

        self.client.force_login(self.keeper)
        files = [
            SimpleUploadedFile("a.png", png(), content_type="image/png"),
            SimpleUploadedFile("b.png", png(b"\xff\x00\x00\xff"), content_type="image/png"),
        ]
        self.assertEqual(self.client.post(upload, {"images": files}).status_code, 302)
        self.assertEqual(item.images.count(), 2)
        self.assertEqual(self.client.get(gallery).status_code, 200)

        image = item.images.first()
        file_url = reverse("inventory:item_image_file", args=[image.pk])
        response = self.client.get(file_url)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(b"".join(response.streaming_content).startswith(b"\x89PNG"))

        self.client.force_login(self.ceo)
        self.assertEqual(self.client.get(gallery).status_code, 200)
        response = self.client.get(file_url)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(b"".join(response.streaming_content).startswith(b"\x89PNG"))

        for actor in (self.middle, self.employee):
            self.client.force_login(actor)
            self.assertEqual(self.client.get(gallery).status_code, 403)
            self.assertEqual(self.client.get(file_url).status_code, 403)
            self.assertEqual(
                self.client.post(
                    upload, {"images": [SimpleUploadedFile("c.png", png(), content_type="image/png")]}
                ).status_code,
                403,
            )

        self.client.force_login(self.keeper)
        self.assertEqual(self.client.post(reverse("inventory:item_image_delete", args=[image.pk])).status_code, 302)
        self.assertEqual(item.images.count(), 1)

    def test_storekeeper_manages_units_and_request_unit_is_a_choice(self):
        self.client.force_login(self.keeper)
        response = self.client.post(reverse("inventory:units"), {"name": "کارتن", "is_active": "on"})
        self.assertEqual(response.status_code, 302)
        unit = Unit.objects.get(name="کارتن")
        self.assertEqual(unit.created_by, self.keeper)
        self.assertTrue(unit.code)
        for actor in (self.employee, self.middle, self.ceo):
            self.client.force_login(actor)
            self.assertEqual(self.client.get(reverse("inventory:units")).status_code, 403)

        self.client.force_login(self.keeper)
        self.assertContains(self.client.get(reverse("inventory:item_create")), "کارتن")

        self.employee.signature_png = png()
        self.employee.save(update_fields=["signature_png"])
        self.client.force_login(self.employee)
        payload = request_payload(["پیچ"], self.project.pk, self.task.pk)
        payload["lines-0-requested_unit"] = "واحد دلبخواه"
        self.assertEqual(self.client.post(reverse("inventory:request_create"), payload).status_code, 200)
        self.assertFalse(RequestCase.objects.exists())
        payload["lines-0-requested_unit"] = "عدد"
        self.assertEqual(self.client.post(reverse("inventory:request_create"), payload).status_code, 302)
        self.assertEqual(GoodsRequest.objects.get().requested_unit, "عدد")

    def test_requester_storekeeper_chat_is_independent_and_aligned(self):
        self.employee.signature_png = png()
        self.employee.save(update_fields=["signature_png"])
        self.client.force_login(self.employee)
        self.assertEqual(
            self.client.post(
                reverse("inventory:request_create"),
                request_payload(["کابل شبکه"], self.project.pk, self.task.pk),
            ).status_code,
            302,
        )
        req = GoodsRequest.objects.get()
        initial_status = req.status
        chat_url = reverse("inventory:request_chat_send", args=[req.pk])
        detail_url = reverse("inventory:request_line", args=[req.pk])

        # Requester sends a message; status does not change.
        resp = self.client.post(chat_url, {"message": "سلام، رنگ آبی باشد."})
        self.assertRedirects(resp, f"{detail_url}#requester-chat")
        req.refresh_from_db()
        self.assertEqual(req.status, initial_status)

        # Storekeeper replies; status still does not change.
        self.client.force_login(self.keeper)
        resp = self.client.post(chat_url, {"message": "چشم، بررسی می‌کنم."})
        self.assertRedirects(resp, f"{detail_url}#requester-chat")
        req.refresh_from_db()
        self.assertEqual(req.status, initial_status)

        # Storekeeper sees own message with is-mine (right) and requester's with is-other (left).
        keeper_html = self.client.get(detail_url).content.decode("utf-8")
        self.assertIn('chat-row is-other', keeper_html)
        self.assertIn('chat-row is-mine', keeper_html)
        self.assertIn("سلام، رنگ آبی باشد.", keeper_html)
        self.assertIn("چشم، بررسی می‌کنم.", keeper_html)

        # Requester sees own message with is-mine (right) and storekeeper's with is-other (left).
        self.client.force_login(self.employee)
        emp_html = self.client.get(detail_url).content.decode("utf-8")
        self.assertIn('chat-row is-mine', emp_html)
        self.assertIn('chat-row is-other', emp_html)

        # Other roles (e.g. middle manager / CEO) cannot post to requester-storekeeper chat.
        for actor in (self.middle, self.ceo):
            self.client.force_login(actor)
            self.assertIn(self.client.post(chat_url, {"message": "تست"}).status_code, (403, 404))
