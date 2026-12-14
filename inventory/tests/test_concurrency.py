"""تست‌های هم‌زمانی روی PostgreSQL واقعی.

این تست‌ها نیاز به پایگاه‌داده PostgreSQL دارند (TransactionTestCase با
تراکنش واقعی و چند اتصال هم‌زمان). با اسکریپت scripts/run_tests.py اجرا می‌شوند.
"""
import threading
from decimal import Decimal

from django.db import connections
from django.test import TransactionTestCase

from inventory import services
from inventory.models import (
    Document,
    DocumentStatus,
    DocumentType,
    ItemUnitStatus,
    LineDirection,
    StockLedgerEntry,
)

from . import factories as f


def run_in_threads(targets):
    """اجرای هم‌زمان توابع و بازگرداندن نتیجه/خطای هر کدام."""
    results = [None] * len(targets)
    errors = [None] * len(targets)
    barrier = threading.Barrier(len(targets))

    def worker(index, func):
        try:
            barrier.wait(timeout=20)
            results[index] = func()
        except Exception as exc:  # noqa: BLE001 - ثبت خطای هر نخ
            errors[index] = exc
        finally:
            connections.close_all()

    threads = [
        threading.Thread(target=worker, args=(index, func))
        for index, func in enumerate(targets)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    for thread in threads:
        if thread.is_alive():
            raise AssertionError("یک نخ هم‌زمان بسته نشد (احتمال deadlock).")
    return results, errors


class ConcurrentIssueTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.keeper = f.make_storekeeper()
        self.item = f.make_bulk_item()
        f.stock_up(self.item, 100, self.keeper)
        self.item.refresh_from_db()
        self.assertEqual(self.item.stock, Decimal("100"))

    def _issue_document(self, quantity):
        document = f.new_document(
            DocumentType.ISSUE,
            self.keeper,
            recipient_name="واحد فنی",
            issue_reason="برداشت هم‌زمان",
        )
        f.add_bulk_line(document, self.item, quantity, LineDirection.OUT)
        return document.pk

    def test_two_concurrent_issues_cannot_make_stock_negative(self):
        first_doc = self._issue_document(60)
        second_doc = self._issue_document(60)

        def post(doc_id):
            return services.post_document(doc_id, self.keeper)

        results, errors = run_in_threads(
            [lambda: post(first_doc), lambda: post(second_doc)]
        )

        successes = [result for result in results if result is not None]
        failures = [error for error in errors if error is not None]

        self.assertEqual(len(successes), 1, msg=f"errors={failures}")
        self.assertEqual(len(failures), 1, msg=f"results={successes}")
        self.assertIsInstance(failures[0], services.PostingError)

        self.item.refresh_from_db()
        self.assertEqual(self.item.stock, Decimal("40"))
        self.assertGreaterEqual(self.item.stock, 0)

        self.assertEqual(
            Document.objects.filter(
                status=DocumentStatus.POSTED, pk__in=[first_doc, second_doc]
            ).count(),
            1,
        )
        self.assertEqual(StockLedgerEntry.objects.filter(item=self.item).count(), 2)

    def test_many_concurrent_issues_keep_balance_consistent(self):
        doc_ids = [self._issue_document(30) for _ in range(6)]

        def post(doc_id):
            return services.post_document(doc_id, self.keeper)

        results, errors = run_in_threads([lambda doc_id=doc_id: post(doc_id) for doc_id in doc_ids])

        successes = [result for result in results if result is not None]
        self.assertEqual(len(successes), 3, msg=f"errors={[str(e) for e in errors if e]}")

        self.item.refresh_from_db()
        self.assertEqual(self.item.stock, Decimal("10"))
        self.assertGreaterEqual(self.item.stock, 0)
        ledger_sum = sum(
            entry.quantity_delta
            for entry in StockLedgerEntry.objects.filter(item=self.item)
        )
        self.assertEqual(ledger_sum, Decimal("10"))


class ConcurrentSerialIssueTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.keeper = f.make_storekeeper()
        self.item = f.make_serial_item()
        f.stock_up(self.item, 2, self.keeper)
        self.units = list(self.item.units.order_by("internal_id"))
        self.assertEqual(len(self.units), 2)

    def _issue_with_unit(self, unit, reason="برداشت هم‌زمان"):
        document = f.new_document(
            DocumentType.ISSUE,
            self.keeper,
            recipient_name="واحد فنی",
            issue_reason=reason,
        )
        f.add_serial_out_line(document, self.item, [unit])
        return document.pk

    def test_same_unit_cannot_be_issued_twice_concurrently(self):
        unit = self.units[0]
        first_doc = self._issue_with_unit(unit)
        second_doc = self._issue_with_unit(unit)

        def post(doc_id):
            return services.post_document(doc_id, self.keeper)

        results, errors = run_in_threads(
            [lambda: post(first_doc), lambda: post(second_doc)]
        )

        successes = [result for result in results if result is not None]
        failures = [error for error in errors if error is not None]
        self.assertEqual(len(successes), 1, msg=f"errors={failures}")
        self.assertEqual(len(failures), 1)

        unit.refresh_from_db()
        self.assertEqual(unit.status, ItemUnitStatus.ISSUED)
        issued_entries = StockLedgerEntry.objects.filter(unit=unit)
        self.assertEqual(issued_entries.count(), 2)  # یک ورود + یک خروج
        self.assertEqual(
            issued_entries.filter(quantity_delta=-1).count(),
            1,
            msg="یک قطعه نباید دو بار خارج شود.",
        )

        self.item.refresh_from_db()
        self.assertEqual(self.item.stock, Decimal("1"))

    def test_two_different_units_can_be_issued_concurrently(self):
        first_doc = self._issue_with_unit(self.units[0])
        second_doc = self._issue_with_unit(self.units[1])

        def post(doc_id):
            return services.post_document(doc_id, self.keeper)

        results, errors = run_in_threads(
            [lambda: post(first_doc), lambda: post(second_doc)]
        )

        self.assertEqual([error for error in errors if error is not None], [])
        self.assertEqual(len([result for result in results if result is not None]), 2)
        self.item.refresh_from_db()
        self.assertEqual(self.item.stock, Decimal("0"))


class ConcurrentReceiptTests(TransactionTestCase):
    reset_sequences = True

    def test_concurrent_receipts_sum_correctly(self):
        keeper = f.make_storekeeper()
        item = f.make_bulk_item()

        doc_ids = []
        for _ in range(4):
            document = f.new_document(DocumentType.RECEIPT, keeper)
            f.add_bulk_line(document, item, 25)
            doc_ids.append(document.pk)

        def post(doc_id):
            return services.post_document(doc_id, keeper)

        results, errors = run_in_threads([lambda doc_id=doc_id: post(doc_id) for doc_id in doc_ids])

        self.assertEqual([error for error in errors if error is not None], [])
        item.refresh_from_db()
        self.assertEqual(item.stock, Decimal("100"))
