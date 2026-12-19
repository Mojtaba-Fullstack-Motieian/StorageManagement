"""تست مسیرهای رابط کاربری: ثبت ورود، خروج، گزارش‌ها و API قطعه‌ها."""
import json
import re
from decimal import Decimal

from django.test import TestCase

from inventory import services
from inventory.models import (
    Document,
    DocumentStatus,
    DocumentType,
    Item,
    ItemUnitStatus,
    LineDirection,
)

from . import factories as f


class DashboardAndListTests(TestCase):
    def setUp(self):
        self.keeper = f.make_storekeeper()
        self.item = f.make_bulk_item(name="پیچ آزمایشی", code="HW-9")
        self.item.manufacturer_model_code = "DIN933"
        self.item.save()
        f.stock_up(self.item, 5, self.keeper)
        self.client.force_login(self.keeper)

    def test_dashboard_shows_quick_actions_without_minimum_stock(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn("ثبت ورود", content)
        self.assertIn("ثبت خروج", content)
        self.assertIn("مشاهده موجودی", content)
        self.assertIn("پیچ آزمایشی", content)
        self.assertNotIn("کم‌موجود", content)

    def test_item_search_by_name_code_and_model(self):
        for query in ("پیچ", "HW-9", "DIN933"):
            response = self.client.get("/items/", {"q": query})
            self.assertEqual(response.status_code, 200)
            self.assertIn("پیچ آزمایشی", response.content.decode(), msg=query)

    def test_item_pages_do_not_show_minimum_stock(self):
        for url in ("/items/", f"/items/{self.item.pk}/", "/items/new/", "/reports/stock/"):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200)
            self.assertNotContains(response, "حداقل موجودی")
            self.assertNotContains(response, "کم‌موجود")

    def test_item_detail_shows_ledger(self):
        response = self.client.get(f"/items/{self.item.pk}/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("سابقه گردش", response.content.decode())


class DocumentFlowTests(TestCase):
    def setUp(self):
        self.keeper = f.make_storekeeper()
        self.manager = f.make_manager()
        self.item = f.make_bulk_item()

    def _line_payload(self, item, quantity, index=0, **extra):
        payload = {
            f"lines-{index}-item": str(item.pk),
            f"lines-{index}-quantity": str(quantity),
            f"lines-{index}-direction": "in",
            f"lines-{index}-note": "",
            f"lines-{index}-serials_json": "[]",
            f"lines-{index}-units_json": "[]",
        }
        for key, value in extra.items():
            payload[f"lines-{index}-{key}"] = value
        return payload

    def _base_payload(self, count=1, **extra):
        payload = {
            "date": "1403/05/12",
            "paper_number": "",
            "note": "",
            "submission_token": "b" * 32,
            "lines-TOTAL_FORMS": str(count),
            "lines-INITIAL_FORMS": "0",
            "lines-MIN_NUM_FORMS": "1",
            "lines-MAX_NUM_FORMS": "1000",
        }
        payload.update(extra)
        return payload

    def test_receipt_form_page_renders(self):
        stocked_item = f.make_bulk_item(code="BULK-STOCKED")
        f.stock_up(stocked_item, 5, self.keeper)
        self.client.force_login(self.keeper)
        response = self.client.get("/documents/new/receipt/")
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn("اقلام سند", content)
        self.assertIn("submission_token", content)
        self.assertContains(response, 'data-role="item-results"')
        self.assertNotContains(response, 'name="lines-0-total_cost"')
        self.assertNotIn("total_cost", response.context["formset"].forms[0].fields)
        payload = re.search(r'<script id="item-meta" type="application/json">(.*?)</script>', content)
        self.assertIsNotNone(payload)
        item_meta = json.loads(payload.group(1))
        self.assertEqual(Decimal(item_meta[str(self.item.pk)]["stock"]), 0)
        self.assertEqual(Decimal(item_meta[str(stocked_item.pk)]["stock"]), 5)
        self.assertEqual(item_meta[str(stocked_item.pk)]["unit"], stocked_item.get_unit_display())

    def test_issue_url_redirects_to_ready_requests(self):
        self.client.force_login(self.keeper)
        response = self.client.get("/documents/new/issue/")
        self.assertRedirects(response, "/requests/ready/")

    def test_create_draft_then_confirm_then_post(self):
        self.client.force_login(self.keeper)
        payload = self._base_payload()
        payload.update(self._line_payload(self.item, 12))

        response = self.client.post("/documents/new/receipt/", payload)
        self.assertEqual(response.status_code, 302)
        document = Document.objects.get()
        self.assertEqual(document.status, DocumentStatus.DRAFT)
        self.item.refresh_from_db()
        self.assertEqual(self.item.stock, Decimal("0"))

        confirm = self.client.get(f"/documents/{document.pk}/confirm/")
        self.assertEqual(confirm.status_code, 200)
        self.assertIn("خلاصه سند", confirm.content.decode())

        post_response = self.client.post(f"/documents/{document.pk}/post/")
        self.assertEqual(post_response.status_code, 302)
        document.refresh_from_db()
        self.item.refresh_from_db()
        self.assertEqual(document.status, DocumentStatus.POSTED)
        self.assertEqual(self.item.stock, Decimal("12"))

    def test_form_error_is_shown_next_to_field(self):
        self.client.force_login(self.keeper)
        payload = self._base_payload()
        payload.update(self._line_payload(self.item, 0))

        response = self.client.post("/documents/new/receipt/", payload)
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn("error-text", content)
        self.assertIn("مقدار باید بزرگ‌تر از صفر باشد", content)
        self.assertEqual(Document.objects.count(), 0)

    def test_direct_issue_payload_does_not_create_document(self):
        self.client.force_login(self.keeper)
        f.stock_up(self.item, 10, self.keeper)
        payload = self._base_payload()
        payload.update(self._line_payload(self.item, 2, direction="out"))

        response = self.client.post("/documents/new/issue/", payload)
        self.assertRedirects(response, "/requests/ready/")
        self.assertFalse(Document.objects.filter(doc_type=DocumentType.ISSUE).exists())

    def test_serial_receipt_through_http_creates_units(self):
        item = f.make_serial_item(code="SER-HTTP")
        self.client.force_login(self.keeper)
        payload = self._base_payload(submission_token="c" * 32)
        payload.update(
            self._line_payload(
                item,
                0,
                serials_json='["SN-HTTP-1", "SN-HTTP-2"]',
            )
        )

        response = self.client.post("/documents/new/receipt/", payload)
        self.assertEqual(response.status_code, 302)
        document = Document.objects.get(submission_token="c" * 32)
        self.client.post(f"/documents/{document.pk}/post/")

        self.assertEqual(item.units.count(), 2)
        self.assertEqual(
            sorted(item.units.values_list("serial_number", flat=True)),
            ["SN-HTTP-1", "SN-HTTP-2"],
        )

    def test_serial_issue_through_http(self):
        item = f.make_serial_item(code="SER-OUT")
        f.stock_up(item, 2, self.keeper)
        unit = item.units.order_by("internal_id").first()
        self.client.force_login(self.keeper)
        legacy_draft = f.new_document(
            DocumentType.ISSUE, self.keeper, recipient_name="واحد فنی", issue_reason="تعویض قطعه",
        )
        f.link_approved_request(legacy_draft, item, 1)
        req = legacy_draft.goods_request
        legacy_draft.delete()
        response = self.client.post(f"/requests/{req.pk}/", {"action": "renew_reservation"})
        self.assertEqual(response.status_code, 302)
        response = self.client.post(
            f"/requests/{req.pk}/", {"action": "deliver", "units": [unit.pk]},
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(Document.objects.filter(goods_request=req, status=DocumentStatus.POSTED).exists())

        unit.refresh_from_db()
        self.assertEqual(unit.status, ItemUnitStatus.ISSUED)
        item.refresh_from_db()
        self.assertEqual(item.stock, Decimal("1"))

    def test_editing_posted_document_is_forbidden(self):
        document = f.new_document(DocumentType.RECEIPT, self.keeper)
        f.add_bulk_line(document, self.item, 3)
        services.post_document(document.pk, self.keeper)
        self.client.force_login(self.keeper)

        response = self.client.get(f"/documents/{document.pk}/edit/")
        self.assertEqual(response.status_code, 403)

    def test_edit_draft_document_updates_lines(self):
        document = f.new_document(DocumentType.RECEIPT, self.keeper)
        line = f.add_bulk_line(document, self.item, 3)
        self.client.force_login(self.keeper)

        payload = {
            "date": "1403/05/20",
            "paper_number": "۹۹",
            "note": "ویرایش",
            "lines-TOTAL_FORMS": "1",
            "lines-INITIAL_FORMS": "1",
            "lines-MIN_NUM_FORMS": "1",
            "lines-MAX_NUM_FORMS": "1000",
            "lines-0-id": str(line.pk),
            "lines-0-item": str(self.item.pk),
            "lines-0-quantity": "8",
            "lines-0-direction": "in",
            "lines-0-note": "",
            "lines-0-serials_json": "[]",
            "lines-0-units_json": "[]",
        }
        response = self.client.post(f"/documents/{document.pk}/edit/", payload)
        self.assertEqual(response.status_code, 302)
        line.refresh_from_db()
        self.assertEqual(line.quantity, Decimal("8"))


class UnitsApiTests(TestCase):
    def setUp(self):
        self.keeper = f.make_storekeeper()
        self.serial_item = f.make_serial_item(code="SER-API")
        f.stock_up(self.serial_item, 3, self.keeper)
        self.client.force_login(self.keeper)

    def test_api_returns_only_in_stock_units(self):
        unit = self.serial_item.units.order_by("internal_id").first()
        document = f.new_document(
            DocumentType.ISSUE, self.keeper, recipient_name="فنی", issue_reason="تعویض"
        )
        f.add_serial_out_line(document, self.serial_item, [unit])
        services.post_document(document.pk, self.keeper)

        response = self.client.get(f"/items/{self.serial_item.pk}/units.json")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        ids = [row["id"] for row in data["units"]]
        self.assertEqual(len(ids), 2)
        self.assertNotIn(unit.pk, ids)

    def test_api_for_bulk_item_returns_empty(self):
        item = f.make_bulk_item(code="BULK-API")
        response = self.client.get(f"/items/{item.pk}/units.json")
        self.assertEqual(response.json()["units"], [])


class ReportTests(TestCase):
    def setUp(self):
        self.keeper = f.make_storekeeper()
        self.item = f.make_bulk_item()
        f.stock_up(self.item, 20, self.keeper)
        self.client.force_login(self.keeper)

    def test_stock_report_renders(self):
        response = self.client.get("/reports/stock/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("گزارش موجودی فعلی", response.content.decode())

    def test_movement_report_filters_by_type(self):
        response = self.client.get("/reports/movements/", {"type": DocumentType.RECEIPT})
        self.assertEqual(response.status_code, 200)
        self.assertIn("رسید ورود", response.content.decode())

        response = self.client.get("/reports/movements/", {"type": DocumentType.ISSUE})
        self.assertNotIn("REC-", response.content.decode())

    def test_movement_report_rejects_bad_date(self):
        response = self.client.get("/reports/movements/", {"from": "nonsense"})
        self.assertEqual(response.status_code, 200)
