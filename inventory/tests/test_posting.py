"""تست‌های منطق ثبت سند و قواعد موجودی."""
from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase

from inventory import services
from inventory.models import (
    Document,
    DocumentStatus,
    DocumentType,
    ItemUnit,
    ItemUnitStatus,
    LineDirection,
    StockLedgerEntry,
    TrackingMode,
)

from . import factories as f


class DraftBehaviourTests(TestCase):
    def setUp(self):
        self.keeper = f.make_storekeeper()
        self.item = f.make_bulk_item(min_stock="10")

    def test_draft_does_not_change_stock(self):
        document = f.new_document(DocumentType.RECEIPT, self.keeper)
        f.add_bulk_line(document, self.item, 100)

        self.item.refresh_from_db()
        self.assertEqual(self.item.stock, Decimal("0"))
        self.assertEqual(StockLedgerEntry.objects.count(), 0)
        self.assertEqual(document.status, DocumentStatus.DRAFT)

    def test_draft_issue_does_not_change_stock(self):
        f.stock_up(self.item, 50, self.keeper)
        document = f.new_document(
            DocumentType.ISSUE,
            self.keeper,
            recipient_name="واحد تولید",
            issue_reason="مصرف خط",
        )
        f.add_bulk_line(document, self.item, 20, LineDirection.OUT)

        self.item.refresh_from_db()
        self.assertEqual(self.item.stock, Decimal("50"))


class ReceiptPostingTests(TestCase):
    def setUp(self):
        self.keeper = f.make_storekeeper()
        self.manager = f.make_manager()

    def test_receipt_increases_stock_and_writes_ledger(self):
        item = f.make_bulk_item()
        document = f.new_document(DocumentType.RECEIPT, self.keeper)
        f.add_bulk_line(document, item, 25)

        services.post_document(document.pk, self.keeper)

        item.refresh_from_db()
        document.refresh_from_db()
        self.assertEqual(item.stock, Decimal("25"))
        self.assertEqual(document.status, DocumentStatus.POSTED)
        self.assertEqual(document.posted_by, self.keeper)
        entry = StockLedgerEntry.objects.get(document=document)
        self.assertEqual(entry.quantity_delta, Decimal("25"))
        self.assertEqual(entry.balance_after, Decimal("25"))

    def test_serial_receipt_creates_unique_internal_ids(self):
        item = f.make_serial_item()
        document = f.new_document(DocumentType.RECEIPT, self.keeper)
        f.add_serial_in_line(document, item, ["SN-1", "SN-2", "SN-3"])

        services.post_document(document.pk, self.keeper)

        units = item.units.order_by("internal_id")
        self.assertEqual(units.count(), 3)
        self.assertEqual(len({unit.internal_id for unit in units}), 3)
        self.assertEqual(
            sorted(units.values_list("serial_number", flat=True)), ["SN-1", "SN-2", "SN-3"]
        )
        item.refresh_from_db()
        self.assertEqual(item.stock, Decimal("3"))

    def test_serial_receipt_without_serial_number_is_allowed(self):
        item = f.make_serial_item()
        document = f.new_document(DocumentType.RECEIPT, self.keeper)
        f.add_serial_in_line(document, item, ["", ""])

        services.post_document(document.pk, self.keeper)

        self.assertEqual(item.units.count(), 2)
        self.assertEqual(item.units.filter(serial_number="").count(), 2)

    def test_duplicate_serial_for_same_item_rejected(self):
        item = f.make_serial_item()
        f.stock_up(item, 1, self.keeper)
        document = f.new_document(DocumentType.RECEIPT, self.keeper)
        f.add_serial_in_line(document, item, ["SN-SER-1-0"])

        with self.assertRaises(services.PostingError):
            services.post_document(document.pk, self.keeper)
        self.assertEqual(item.units.count(), 1)


class IssuePostingTests(TestCase):
    def setUp(self):
        self.keeper = f.make_storekeeper()

    def test_issue_decreases_stock(self):
        item = f.make_bulk_item()
        f.stock_up(item, 40, self.keeper)
        document = f.new_document(
            DocumentType.ISSUE, self.keeper, recipient_name="واحد فنی", issue_reason="تعمیر"
        )
        f.add_bulk_line(document, item, 15, LineDirection.OUT)

        services.post_document(document.pk, self.keeper)

        item.refresh_from_db()
        self.assertEqual(item.stock, Decimal("25"))

    def test_issue_beyond_stock_is_rejected(self):
        item = f.make_bulk_item()
        f.stock_up(item, 10, self.keeper)
        document = f.new_document(
            DocumentType.ISSUE, self.keeper, recipient_name="واحد فنی", issue_reason="تعمیر"
        )
        f.add_bulk_line(document, item, 11, LineDirection.OUT)

        with self.assertRaises(services.PostingError) as ctx:
            services.post_document(document.pk, self.keeper)
        self.assertIn("کافی نیست", ctx.exception.message)

        item.refresh_from_db()
        document.refresh_from_db()
        self.assertEqual(item.stock, Decimal("10"))
        self.assertEqual(document.status, DocumentStatus.DRAFT)
        self.assertEqual(StockLedgerEntry.objects.filter(document=document).count(), 0)

    def test_issue_requires_recipient_and_reason(self):
        item = f.make_bulk_item()
        f.stock_up(item, 10, self.keeper)
        document = f.new_document(DocumentType.ISSUE, self.keeper)
        f.add_bulk_line(document, item, 1, LineDirection.OUT)

        with self.assertRaises(services.PostingError) as ctx:
            services.post_document(document.pk, self.keeper)
        joined = " ".join(ctx.exception.all_messages())
        self.assertIn("تحویل‌گیرنده", joined)
        self.assertIn("علت خروج", joined)

    def test_serial_issue_marks_unit_as_issued(self):
        item = f.make_serial_item()
        f.stock_up(item, 2, self.keeper)
        unit = item.units.order_by("internal_id").first()
        document = f.new_document(
            DocumentType.ISSUE, self.keeper, recipient_name="واحد فنی", issue_reason="تعویض"
        )
        f.add_serial_out_line(document, item, [unit])

        services.post_document(document.pk, self.keeper)

        unit.refresh_from_db()
        item.refresh_from_db()
        self.assertEqual(unit.status, ItemUnitStatus.ISSUED)
        self.assertEqual(unit.issued_document_id, document.pk)
        self.assertEqual(item.stock, Decimal("1"))

    def test_serial_quantity_is_derived_from_selected_units(self):
        item = f.make_serial_item()
        f.stock_up(item, 3, self.keeper)
        units = list(item.units.order_by("internal_id")[:2])
        document = f.new_document(
            DocumentType.ISSUE, self.keeper, recipient_name="واحد فنی", issue_reason="تعویض"
        )
        line = f.add_serial_out_line(document, item, units)
        # مقدار ذخیره‌شده صفر است اما مقدار مؤثر از تعداد قطعه‌ها می‌آید
        self.assertEqual(line.quantity, Decimal("0"))
        self.assertEqual(line.effective_quantity(), Decimal("2"))

        services.post_document(document.pk, self.keeper)
        item.refresh_from_db()
        self.assertEqual(item.stock, Decimal("1"))

    def test_unit_from_another_item_is_rejected(self):
        item_a = f.make_serial_item(code="SER-A")
        item_b = f.make_serial_item(code="SER-B")
        f.stock_up(item_a, 1, self.keeper)
        unit_b = ItemUnit.objects.create(item=item_b, internal_id="MANUAL-B-1")
        document = f.new_document(
            DocumentType.ISSUE, self.keeper, recipient_name="واحد فنی", issue_reason="تعویض"
        )
        f.add_serial_out_line(document, item_a, [unit_b])

        with self.assertRaises(services.PostingError):
            services.post_document(document.pk, self.keeper)

    def test_same_unit_twice_in_one_document_rejected(self):
        item = f.make_serial_item()
        f.stock_up(item, 1, self.keeper)
        unit = item.units.first()
        document = f.new_document(
            DocumentType.ISSUE, self.keeper, recipient_name="واحد فنی", issue_reason="تعویض"
        )
        f.add_serial_out_line(document, item, [unit])
        f.add_serial_out_line(document, item, [unit])

        with self.assertRaises(services.PostingError):
            services.post_document(document.pk, self.keeper)
        unit.refresh_from_db()
        self.assertEqual(unit.status, ItemUnitStatus.IN_STOCK)


class IdempotencyTests(TestCase):
    def setUp(self):
        self.keeper = f.make_storekeeper()
        self.item = f.make_bulk_item()

    def test_posting_twice_has_no_extra_effect(self):
        document = f.new_document(DocumentType.RECEIPT, self.keeper)
        f.add_bulk_line(document, self.item, 10)

        services.post_document(document.pk, self.keeper)
        services.post_document(document.pk, self.keeper)

        self.item.refresh_from_db()
        self.assertEqual(self.item.stock, Decimal("10"))
        self.assertEqual(StockLedgerEntry.objects.filter(document=document).count(), 1)

    def test_serial_posting_twice_does_not_duplicate_units(self):
        item = f.make_serial_item()
        document = f.new_document(DocumentType.RECEIPT, self.keeper)
        f.add_serial_in_line(document, item, ["SN-A", "SN-B"])

        services.post_document(document.pk, self.keeper)
        services.post_document(document.pk, self.keeper)

        self.assertEqual(item.units.count(), 2)

    def test_same_submission_token_creates_single_document(self):
        token = "a" * 32
        payload = {
            "date": "1403/05/12",
            "paper_number": "",
            "note": "",
            "submission_token": token,
            "lines-TOTAL_FORMS": "1",
            "lines-INITIAL_FORMS": "0",
            "lines-MIN_NUM_FORMS": "1",
            "lines-MAX_NUM_FORMS": "1000",
            "lines-0-item": str(self.item.pk),
            "lines-0-quantity": "7",
            "lines-0-direction": "in",
            "lines-0-note": "",
        }
        self.client.force_login(self.keeper)
        first = self.client.post("/documents/new/receipt/", payload)
        second = self.client.post("/documents/new/receipt/", payload)

        self.assertEqual(first.status_code, 302)
        self.assertEqual(second.status_code, 302)
        self.assertEqual(Document.objects.filter(submission_token=token).count(), 1)
        self.assertEqual(Document.objects.count(), 1)


class ImmutabilityTests(TestCase):
    def setUp(self):
        self.keeper = f.make_storekeeper()
        self.manager = f.make_storekeeper("adjustment-keeper")
        self.item = f.make_bulk_item()

    def test_posted_document_cannot_be_saved_again(self):
        document = f.new_document(DocumentType.RECEIPT, self.keeper)
        f.add_bulk_line(document, self.item, 5)
        services.post_document(document.pk, self.keeper)

        document.note = "تلاش برای ویرایش"
        with self.assertRaises(ValidationError):
            document.save()

    def test_posted_document_cannot_be_deleted(self):
        document = f.new_document(DocumentType.RECEIPT, self.keeper)
        f.add_bulk_line(document, self.item, 5)
        services.post_document(document.pk, self.keeper)

        with self.assertRaises(ValidationError):
            document.delete()
        self.assertTrue(Document.objects.filter(pk=document.pk).exists())

    def test_ledger_entry_cannot_be_deleted(self):
        document = f.new_document(DocumentType.RECEIPT, self.keeper)
        f.add_bulk_line(document, self.item, 5)
        services.post_document(document.pk, self.keeper)
        entry = StockLedgerEntry.objects.get(document=document)

        with self.assertRaises(ValidationError):
            entry.delete()

    def test_adjustment_creates_traceable_document(self):
        document = f.new_document(DocumentType.RECEIPT, self.keeper)
        f.add_bulk_line(document, self.item, 20)
        services.post_document(document.pk, self.keeper)

        adjustment = f.new_document(
            DocumentType.ADJUSTMENT,
            self.manager,
            adjustment_reason="شمارش دوره‌ای",
            related_document=document,
        )
        f.add_bulk_line(adjustment, self.item, 4, LineDirection.OUT)
        services.post_document(adjustment.pk, self.manager)

        self.item.refresh_from_db()
        self.assertEqual(self.item.stock, Decimal("16"))
        adjustment.refresh_from_db()
        self.assertEqual(adjustment.related_document, document)
        self.assertEqual(adjustment.adjustment_reason, "شمارش دوره‌ای")

    def test_adjustment_requires_reason(self):
        document = f.new_document(DocumentType.ADJUSTMENT, self.manager)
        f.add_bulk_line(document, self.item, 1)

        with self.assertRaises(services.PostingError) as ctx:
            services.post_document(document.pk, self.manager)
        self.assertIn("علت اصلاح", " ".join(ctx.exception.all_messages()))


class TrackingModeTests(TestCase):
    def setUp(self):
        self.keeper = f.make_storekeeper()

    def test_tracking_mode_change_blocked_after_posted_movement(self):
        item = f.make_bulk_item()
        f.stock_up(item, 5, self.keeper)

        item.tracking_mode = TrackingMode.SERIAL
        with self.assertRaises(ValidationError):
            item.save()

    def test_tracking_mode_change_allowed_before_any_movement(self):
        item = f.make_bulk_item()
        item.tracking_mode = TrackingMode.SERIAL
        item.save()
        item.refresh_from_db()
        self.assertEqual(item.tracking_mode, TrackingMode.SERIAL)

    def test_serial_item_requires_piece_unit(self):
        from inventory.models import Item, UnitOfMeasure

        item = Item(
            name="کالای نامعتبر",
            internal_code="BAD-1",
            unit=UnitOfMeasure.METER,
            tracking_mode=TrackingMode.SERIAL,
        )
        with self.assertRaises(ValidationError):
            item.save()
