from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier
from struct import pack
from zlib import compress, crc32

from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import close_old_connections, connection
from django.test import TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import Role, User
from inventory.models import ApprovalPolicy, AuditEvent, Document, DocumentType, GoodsRequest, Item, Notification, Project, RequestCase, RequestStatus as State, Task
from inventory.services import PostingError, post_document
from inventory.workflow import process
from .factories import add_serial_in_line, make_bulk_item, make_serial_item, new_document, stock_up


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
                     f"lines-{index}-requested_unit": "عدد", f"lines-{index}-needed_on": "2026-12-20"})
    return data


class WorkflowFixtures:
    def bootstrap(self):
        self.keeper = User.objects.create(username="keeper", role=Role.STOREKEEPER)
        self.middle = User.objects.create(username="middle", role=Role.MIDDLE)
        self.ceo = User.objects.create(username="ceo", role=Role.CEO)
        self.employee = User.objects.create(username="employee", role=Role.EMPLOYEE, supervisor=self.middle)
        self.project = Project.objects.create(code="PRJ-1", name="پروژه نمونه", created_by=self.ceo)
        self.task = Task.objects.create(project=self.project, name="تسک نمونه", created_by=self.middle)
        self.item = make_bulk_item()
        self.item.consumable = False
        self.item.project_related = False
        self.item.approval_policy = ApprovalPolicy.NONE
        self.item.save()

    def new(self, policy=ApprovalPolicy.NONE, purchase=False, quantity=1):
        self.item.approval_policy = policy
        self.item.save()
        req = GoodsRequest.objects.create(requester=self.employee, description="قطعه", requested_quantity=quantity, quantity=quantity)
        if purchase:
            process(req.pk, self.keeper, "purchase", {"reason": "بررسی خرید", "policy": ApprovalPolicy.BOTH})
        else:
            process(req.pk, self.keeper, "match", {"item": self.item, "policy": ApprovalPolicy.MIDDLE if policy == ApprovalPolicy.NONE else policy})
        req.refresh_from_db()
        if policy == ApprovalPolicy.NONE and not purchase:
            self.decide(req, self.middle)
        return req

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
        item.approval_policy = ApprovalPolicy.MIDDLE
        item.save()
        receipt = new_document(DocumentType.RECEIPT, self.keeper)
        add_serial_in_line(receipt, item, ["SERIAL-100", "SERIAL-200"])
        post_document(receipt.pk, self.keeper)
        case = RequestCase.objects.create(requester=self.employee)
        req = GoodsRequest.objects.create(case=case, requester=self.employee, description="موتور درخواستی",
                                          requested_quantity=2, quantity=2)
        process(req.pk, self.keeper, "match", {"item": item, "policy": ApprovalPolicy.BOTH})
        req.refresh_from_db()
        self.decide(req, self.middle)
        self.decide(req, self.ceo)
        print_url = reverse("inventory:request_print", args=[case.pk])
        self.client.force_login(self.employee)
        before = self.client.get(print_url)
        self.assertContains(before, "موتور تک‌قطعه‌ای")
        self.assertContains(before, "پس از تحویل ثبت می‌شود")
        self.assertNotContains(before, "SERIAL-100")
        self.client.force_login(self.keeper)
        form_page = self.client.get(reverse("inventory:request_line", args=[req.pk]))
        self.assertContains(form_page, "SERIAL-100")
        self.assertContains(form_page, 'type="checkbox"')
        process(req.pk, self.keeper, "deliver", {"units": list(item.units.order_by("pk"))})
        for actor in (self.employee, self.middle, self.ceo, self.keeper):
            self.client.force_login(actor)
            printed = self.client.get(print_url)
            self.assertContains(printed, "موتور تک‌قطعه‌ای")
            self.assertContains(printed, "SERIAL-100")
            self.assertContains(printed, "SERIAL-200")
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
        self.item.consumable = None
        self.item.project_related = None
        self.item.approval_policy = None
        self.item.save()
        req = GoodsRequest.objects.create(requester=self.employee, description="کالای قدیمی",
                                          requested_quantity=1, quantity=1)
        self.client.force_login(self.keeper)
        url = reverse("inventory:request_line", args=[req.pk])
        response = self.client.post(url, {"action": "review", "decision": "match", "item": self.item.pk,
                                          "middle": self.middle.pk, "policy": ApprovalPolicy.MIDDLE})
        self.assertEqual(response.status_code, 302)
        req.refresh_from_db()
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

    def test_missing_approver_reports_unsent_request(self):
        self.employee.supervisor = None
        self.employee.save(update_fields=["supervisor"])
        req = GoodsRequest.objects.create(requester=self.employee, description="قطعه",
                                          requested_quantity=1, quantity=1)
        self.client.force_login(self.keeper)
        response = self.client.post(reverse("inventory:request_line", args=[req.pk]),
                                    {"action": "review", "decision": "match", "item": self.item.pk,
                                     "policy": ApprovalPolicy.MIDDLE}, follow=True)
        self.assertContains(response, "به مدیر میانی ارسال نشد")
        req.refresh_from_db()
        self.assertEqual(req.status, State.ROUTE)
        self.assertFalse(Notification.objects.filter(recipient=self.middle, event__goods_request=req).exists())

    def test_keeper_selects_approval_path_per_line(self):
        self.client.force_login(self.keeper)
        for policy in (ApprovalPolicy.MIDDLE, ApprovalPolicy.BOTH):
            req = GoodsRequest.objects.create(requester=self.employee, description="قطعه",
                                              requested_quantity=1, quantity=1)
            url = reverse("inventory:request_line", args=[req.pk])
            response = self.client.get(url)
            self.assertContains(response, "فقط امضای مدیر میانی")
            self.assertContains(response, "امضای مدیر میانی و سپس مدیرعامل")
            response = self.client.post(url, {"action": "review", "decision": "match", "item": self.item.pk})
            self.assertEqual(response.status_code, 200)
            req.refresh_from_db()
            self.assertEqual(req.status, State.NEW)
            response = self.client.post(url, {"action": "review", "decision": "match", "item": self.item.pk, "policy": policy})
            self.assertEqual(response.status_code, 302)
            req.refresh_from_db()
            self.assertEqual(req.policy, policy)
            self.decide(req, self.middle)
            if policy == ApprovalPolicy.BOTH:
                self.assertEqual(req.status, State.CEO)
                self.client.force_login(self.ceo)
                self.assertNotContains(self.client.get(url), "امضاهای لازم برای این قلم")
                self.assertEqual(self.client.post(url, {"action": "refer", "policy": ApprovalPolicy.MIDDLE,
                                                       "middle": self.middle.pk, "reason": "تغییر"}).status_code, 403)
                self.decide(req, self.ceo)
                self.client.force_login(self.keeper)
            self.assertEqual(req.status, State.READY)
            stock_up(self.item, 1, self.keeper)
            process(req.pk, self.keeper, "deliver", {})
            req.refresh_from_db()
            self.assertEqual(req.status, State.DELIVERED)

    def test_purchase_requires_both_approvals_and_one_decision(self):
        req = GoodsRequest.objects.create(requester=self.employee, description="قطعه",
                                          requested_quantity=1, quantity=1)
        url = reverse("inventory:request_line", args=[req.pk])
        self.client.force_login(self.keeper)
        response = self.client.get(url)
        self.assertContains(response, 'name="action" value="review"', count=1)
        self.assertNotContains(response, 'name="action" value="purchase"')
        self.assertContains(response, 'name="decision"', count=2)
        response = self.client.post(url, {"action": "review", "decision": ["match", "purchase"],
                                          "item": self.item.pk, "policy": ApprovalPolicy.MIDDLE, "reason": "خرید"})
        self.assertEqual(response.status_code, 200)
        req.refresh_from_db()
        self.assertEqual(req.status, State.NEW)
        response = self.client.post(url, {"action": "review", "decision": "purchase",
                                          "policy": ApprovalPolicy.MIDDLE, "reason": "خرید"})
        self.assertEqual(response.status_code, 302)
        req.refresh_from_db()
        self.assertTrue(req.purchase)
        self.assertEqual(req.policy, ApprovalPolicy.BOTH)
        process(req.pk, self.keeper, "refer", {"middle": self.middle, "policy": ApprovalPolicy.MIDDLE, "reason": "بازبینی"})
        req.refresh_from_db()
        self.assertEqual(req.policy, ApprovalPolicy.BOTH)
        self.decide(req, self.middle)
        self.assertEqual(req.status, State.CEO)
        self.decide(req, self.ceo)
        self.assertEqual(req.status, State.PURCHASED)

        other = GoodsRequest.objects.create(requester=self.employee, description="خرید",
                                           requested_quantity=2, quantity=2)
        process(other.pk, self.keeper, "purchase", {"reason": "خرید", "policy": ApprovalPolicy.MIDDLE,
                                                   "item": self.item, "quantity": 1})
        other.refresh_from_db()
        self.assertEqual((other.policy, other.item_id, other.quantity), (ApprovalPolicy.BOTH, None, 2))
        other.policy = ApprovalPolicy.MIDDLE
        other.save(update_fields=["policy"])
        self.decide(other, self.middle)
        self.assertEqual(other.status, State.CEO)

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
        self.assertEqual(req.status, State.PURCHASED)
        self.assertFalse(Document.objects.exists())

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
        self.assertContains(self.client.get(reverse("inventory:request_detail", args=[req.pk])), "تعیین مسیر بررسی یا خرید")
        process(req.pk, self.keeper, "refer", data)
        req.refresh_from_db()
        self.assertEqual(req.status, State.MIDDLE)
        self.assertEqual(req.middle, replacement)
        self.assertTrue(AuditEvent.objects.filter(goods_request=req, kind="approve", actor=self.middle).exists())
        self.assertTrue(AuditEvent.objects.filter(goods_request=req, kind="referred").exists())
        self.assertContains(self.client.get(reverse("inventory:request_detail", args=[req.pk])), "تاریخچه")

    def test_delivery_atomicity_and_policy_refresh(self):
        req = self.new(quantity=2)
        stock_up(self.item, 1, self.keeper)
        with self.assertRaises(PostingError):
            process(req.pk, self.keeper, "deliver", {})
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
        stock_up(self.item, 1, self.keeper)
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
        self.assertContains(self.client.get(reverse("inventory:request_line", args=[first_line.pk])), "ارجاع برای بازبینی مدیر")
        form_data = {"name": "کالای جدید", "internal_code": "NEW", "unit": "pcs", "tracking_mode": "bulk", "consumable": "0", "project_related": "1", "approval_policy": "none"}
        self.assertContains(self.client.post(reverse("inventory:item_create"), form_data), "پروژه را انتخاب کنید")
        form_data["project_related"] = "0"
        self.assertEqual(self.client.post(reverse("inventory:item_create"), form_data).status_code, 302)
        item = Item.objects.get(internal_code="NEW")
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
        for actor, name in ((self.employee, "کاربر نمونه"), (self.middle, "سرپرست نمونه"), (self.ceo, "مدیر نمونه"), (self.keeper, "انباردار نمونه")):
            actor.signature_png = png()
            actor.first_name = name
            actor.save(update_fields=["first_name", "signature_png"])
        self.client.force_login(self.employee)
        self.assertEqual(self.client.post(reverse("inventory:request_create"), request_payload(["قلم فوری", "قلم مردود", "قلم خرید"], self.project.pk, self.task.pk)).status_code, 302)
        case = RequestCase.objects.get()
        ready, reject, purchase = list(case.lines.order_by("position"))
        process(ready.pk, self.keeper, "match", {"item": self.item, "policy": ApprovalPolicy.MIDDLE})
        ready.refresh_from_db()
        self.decide(ready, self.middle)
        second = make_bulk_item(code="PRIVATE", name="نام داخلی محرمانه")
        second.approval_policy = ApprovalPolicy.MIDDLE
        second.consumable = second.project_related = False
        second.save()
        process(reject.pk, self.keeper, "match", {"item": second, "policy": ApprovalPolicy.MIDDLE})
        reject.refresh_from_db()
        process(reject.pk, self.middle, "reject", {"revision": reject.revision, "reason": "رد نمونه"})
        process(purchase.pk, self.keeper, "purchase", {"reason": "بررسی خرید", "policy": ApprovalPolicy.BOTH})
        purchase.refresh_from_db()
        self.decide(purchase, self.middle)
        self.decide(purchase, self.ceo)
        stock_up(self.item, 2, self.keeper)
        process(ready.pk, self.keeper, "deliver", {})
        with self.assertRaises(ValidationError):
            process(ready.pk, self.keeper, "deliver", {})
        url = reverse("inventory:request_print", args=[case.pk])
        limited = self.client.get(url)
        for text in ("قلم فوری", "قلم مردود", "قلم خرید", "سرپرست اجرایی: سرپرست نمونه", "مدیر عامل", "ردیف 3"):
            self.assertContains(limited, text)
        self.assertNotContains(limited, "مدیر نمونه")
        self.assertContains(limited, "نام داخلی محرمانه")
        self.assertContains(limited, "شماره سریال")
        self.client.force_login(self.keeper)
        printed = self.client.get(url)
        self.assertContains(printed, "نام داخلی محرمانه")
        self.assertContains(printed, 'class="signature-row"', count=2)
        self.assertContains(printed, 'class="slot"', count=4)
        self.assertContains(printed, "مدیر عامل: مدیر نمونه")
        self.client.force_login(self.middle)
        self.assertContains(self.client.get(url), "قلم فوری")
        old = AuditEvent.objects.get(goods_request=purchase, actor=self.middle, kind="approve")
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
        stock_up(self.item, 1, self.keeper)
        self.race([req.pk, req.pk])

    def test_distinct_requests_cannot_oversell_in_parallel(self):
        first, second = self.new(), self.new()
        stock_up(self.item, 1, self.keeper)
        self.race([first.pk, second.pk])
