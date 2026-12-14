"""ساخت داده آزمایشی برای هر دو نوع کالا و چند سند نمونه.

    python manage.py seed_demo_data
    python manage.py seed_demo_data --reset
"""
import datetime as _dt
import uuid
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction

from accounts.models import Role, User
from inventory import services
from inventory.models import (
    Document,
    DocumentLine,
    DocumentLineUnit,
    DocumentStatus,
    DocumentType,
    Item,
    ItemBalance,
    ItemUnit,
    LineDirection,
    StockLedgerEntry,
    TrackingMode,
    UnitOfMeasure,
)

USERS = [
    ("manager", "مدیر", "انبار", Role.MANAGER),
    ("storekeeper", "انباردار", "شیفت اول", Role.STOREKEEPER),
    ("viewer", "ناظر", "بازدیدکننده", Role.VIEWER),
]

ITEMS = [
    {
        "name": "پیچ شش‌گوش M8",
        "internal_code": "HW-1001",
        "manufacturer_model_code": "DIN933-M8",
        "unit": UnitOfMeasure.PIECE,
        "min_stock": Decimal("200"),
        "tracking_mode": TrackingMode.BULK,
        "opening_qty": Decimal("500"),
    },
    {
        "name": "کابل برق ۳×۲.۵",
        "internal_code": "EL-2001",
        "manufacturer_model_code": "NYM-3x2.5",
        "unit": UnitOfMeasure.METER,
        "min_stock": Decimal("50"),
        "tracking_mode": TrackingMode.BULK,
        "opening_qty": Decimal("120"),
    },
    {
        "name": "روغن هیدرولیک",
        "internal_code": "LB-3001",
        "manufacturer_model_code": "",
        "unit": UnitOfMeasure.LITER,
        "min_stock": Decimal("20"),
        "tracking_mode": TrackingMode.BULK,
        "opening_qty": Decimal("15"),
    },
    {
        "name": "پمپ آب صنعتی",
        "internal_code": "EQ-4001",
        "manufacturer_model_code": "PUMP-X200",
        "unit": UnitOfMeasure.PIECE,
        "min_stock": Decimal("2"),
        "tracking_mode": TrackingMode.SERIAL,
        "opening_serials": ["SN-X200-0001", "SN-X200-0002", "SN-X200-0003"],
    },
    {
        "name": "موتور الکتریکی ۱.۵ کیلووات",
        "internal_code": "EQ-4002",
        "manufacturer_model_code": "MTR-1.5K",
        "unit": UnitOfMeasure.PIECE,
        "min_stock": Decimal("1"),
        "tracking_mode": TrackingMode.SERIAL,
        "opening_serials": ["SN-MTR-9001", "SN-MTR-9002"],
    },
]


class Command(BaseCommand):
    help = "ساخت کاربران، کالاها و اسناد نمونه برای آزمون دستی سامانه."

    def add_arguments(self, parser):
        parser.add_argument(
            "--reset",
            action="store_true",
            help="حذف داده‌های دموی قبلی قبل از ساخت مجدد.",
        )

    def handle(self, *args, **options):
        with transaction.atomic():
            if options["reset"]:
                self._reset()
            users = self._create_users()
            items = self._create_items(users["manager"])
            self._create_opening_documents(items, users["manager"])
            self._create_receipt(items, users["storekeeper"])
            self._create_issue(items, users["storekeeper"])
            self._create_adjustment(items, users["manager"])
            self._create_draft(items, users["storekeeper"])
        self.stdout.write(self.style.SUCCESS("داده آزمایشی با موفقیت ساخته شد."))
        self.stdout.write("کاربران: manager / storekeeper / viewer — گذرواژه همه: Demo@12345")

    def _reset(self):
        StockLedgerEntry.objects.all().delete()
        DocumentLineUnit.objects.all().delete()
        ItemUnit.objects.all().delete()
        DocumentLine.objects.all().delete()
        Document.objects.all().delete()
        ItemBalance.objects.all().delete()
        Item.objects.filter(internal_code__in=[row["internal_code"] for row in ITEMS]).delete()
        User.objects.filter(username__in=[row[0] for row in USERS]).delete()

    def _create_users(self):
        users = {}
        for username, first, last, role in USERS:
            user, created = User.objects.get_or_create(
                username=username,
                defaults={"first_name": first, "last_name": last, "role": role},
            )
            if created:
                user.set_password("Demo@12345")
                user.save()
            users[username] = user
        return users

    def _create_items(self, manager):
        items = {}
        for row in ITEMS:
            item, _ = Item.objects.get_or_create(
                internal_code=row["internal_code"],
                defaults={
                    "name": row["name"],
                    "manufacturer_model_code": row["manufacturer_model_code"],
                    "unit": row["unit"],
                    "min_stock": row["min_stock"],
                    "tracking_mode": row["tracking_mode"],
                    "created_by": manager,
                },
            )
            ItemBalance.objects.get_or_create(item=item)
            items[row["internal_code"]] = item
        return items

    def _new_document(self, doc_type, user, days_ago=0, **extra):
        doc_date = _dt.date.today() - _dt.timedelta(days=days_ago)
        document = Document(
            doc_type=doc_type,
            date=doc_date,
            submission_token=uuid.uuid4().hex,
            created_by=user,
            **extra,
        )
        document.number = services.next_document_number(doc_type, doc_date)
        document.save()
        return document

    def _create_opening_documents(self, items, manager):
        document = self._new_document(
            DocumentType.OPENING, manager, days_ago=30, note="نتیجه شمارش فیزیکی ابتدای دوره"
        )
        position = 0
        for row in ITEMS:
            item = items[row["internal_code"]]
            if item.tracking_mode == TrackingMode.SERIAL:
                line = DocumentLine.objects.create(
                    document=document, item=item, position=position, quantity=Decimal("0")
                )
                for index, serial in enumerate(row["opening_serials"]):
                    DocumentLineUnit.objects.create(
                        line=line, position=index, serial_number=serial
                    )
            else:
                DocumentLine.objects.create(
                    document=document,
                    item=item,
                    position=position,
                    quantity=row["opening_qty"],
                )
            position += 1
        services.post_document(document.pk, manager)

    def _create_receipt(self, items, storekeeper):
        document = self._new_document(
            DocumentType.RECEIPT,
            storekeeper,
            days_ago=10,
            paper_number="۱۴۰۳/۲۲۱",
            note="خرید از تأمین‌کننده",
        )
        DocumentLine.objects.create(
            document=document, item=items["HW-1001"], position=0, quantity=Decimal("300")
        )
        line = DocumentLine.objects.create(
            document=document, item=items["EQ-4001"], position=1, quantity=Decimal("0")
        )
        DocumentLineUnit.objects.create(line=line, position=0, serial_number="SN-X200-0004")
        services.post_document(document.pk, storekeeper)

    def _create_issue(self, items, storekeeper):
        document = self._new_document(
            DocumentType.ISSUE,
            storekeeper,
            days_ago=5,
            recipient_name="واحد تعمیرات — آقای رضایی",
            issue_reason="تعمیر خط تولید",
        )
        DocumentLine.objects.create(
            document=document,
            item=items["HW-1001"],
            position=0,
            quantity=Decimal("120"),
            direction=LineDirection.OUT,
        )
        DocumentLine.objects.create(
            document=document,
            item=items["EL-2001"],
            position=1,
            quantity=Decimal("30"),
            direction=LineDirection.OUT,
        )
        pump = items["EQ-4001"]
        unit = pump.units.filter(status="in_stock").order_by("id").first()
        if unit:
            line = DocumentLine.objects.create(
                document=document,
                item=pump,
                position=2,
                quantity=Decimal("1"),
                direction=LineDirection.OUT,
            )
            DocumentLineUnit.objects.create(line=line, position=0, unit=unit)
        services.post_document(document.pk, storekeeper)

    def _create_adjustment(self, items, manager):
        document = self._new_document(
            DocumentType.ADJUSTMENT,
            manager,
            days_ago=2,
            adjustment_reason="اختلاف در شمارش دوره‌ای",
        )
        DocumentLine.objects.create(
            document=document,
            item=items["LB-3001"],
            position=0,
            quantity=Decimal("3"),
            direction=LineDirection.OUT,
            note="نشتی در حین جابه‌جایی",
        )
        services.post_document(document.pk, manager)

    def _create_draft(self, items, storekeeper):
        document = self._new_document(
            DocumentType.RECEIPT,
            storekeeper,
            days_ago=0,
            note="پیش‌نویس نمونه (بی‌اثر بر موجودی)",
        )
        DocumentLine.objects.create(
            document=document, item=items["EL-2001"], position=0, quantity=Decimal("40")
        )
        assert document.status == DocumentStatus.DRAFT
