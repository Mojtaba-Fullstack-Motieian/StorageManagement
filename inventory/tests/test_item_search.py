from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import Role, User
from inventory.jalali import format_jalali
from inventory.models import ApprovalPolicy, Category, ItemClass, ItemCondition, ItemImage, Project
from .factories import make_bulk_item, make_category, make_serial_item, make_storekeeper, stock_up


class ItemSearchTests(TestCase):
    def setUp(self):
        self.keeper = make_storekeeper()
        self.other = User.objects.create_user(username="employee", role=Role.EMPLOYEE)
        self.category = make_category("تجهیزات")
        self.project = Project.objects.create(code="P1", name="پروژه نمونه")
        self.item = make_serial_item(code="MOTOR-202", name="موتور صنعتی")
        self.item.category = self.category
        self.item.manufacturer_model_code = "ACME-X15"
        self.item.location = "قفسه شمالی"
        self.item.item_class = ItemClass.SPECIALIZED
        self.item.condition = ItemCondition.USED
        self.item.is_loan = True
        self.item.loan_source = "شرکت نمونه"
        self.item.specifications = "توان ۲۲۰ ولت"
        self.item.note = "توضیح آزمایشی"
        self.item.project_related = True
        self.item.project = self.project
        self.item.consumable = False
        self.item.approval_policy = ApprovalPolicy.BOTH
        self.item.created_by = self.keeper
        self.item.save()
        stock_up(self.item, 2, self.keeper)
        self.other_item = make_bulk_item(code="BOLT-1", name="پیچ")
        self.other_item.is_active = False
        self.other_item.save()
        self.url = reverse("inventory:item_search")
        self.client.force_login(self.keeper)

    def search(self, **filters):
        response = self.client.get(self.url, filters)
        self.assertEqual(response.status_code, 200)
        return response

    def test_general_search_matches_partial_name_and_codes(self):
        for text in ("وتور", "tor-20", "cme-x"):
            response = self.search(q=text)
            self.assertEqual(list(response.context["page_obj"].object_list), [self.item])
        self.assertEqual(self.search(q="missing").context["page_obj"].paginator.count, 0)

    def test_combined_filters_and_serial_search(self):
        unit = self.item.units.first()
        response = self.search(category=self.category.pk, item_class="specialized", condition="used", tracking_mode="serial",
                               is_loan="yes", loan_source="نمونه", consumable="no", project_related="yes",
                               project=self.project.pk, approval_policy="both", location="شمالی", specifications="ناموجود",
                               stock_from="۱", stock_to="۳", unit_serial=unit.serial_number)
        self.assertEqual(response.context["page_obj"].paginator.count, 0)
        response = self.search(category=self.category.pk, item_class="specialized", condition="used", tracking_mode="serial",
                               is_loan="yes", loan_source="نمونه", consumable="no", project_related="yes",
                               project=self.project.pk, approval_policy="both", location="شمالی", specifications="ولت",
                               stock_from="۱", stock_to="۳", unit_serial=unit.serial_number)
        self.assertEqual(list(response.context["page_obj"].object_list), [self.item])
        self.assertEqual(self.search(unit_serial="unknown").context["page_obj"].paginator.count, 0)

    def test_unknown_and_status_filters(self):
        self.assertEqual(list(self.search(consumable="unknown", approval_policy="unknown", project="unknown").context["page_obj"].object_list), [self.other_item])
        self.assertEqual(list(self.search(is_active="no", stock_state="empty").context["page_obj"].object_list), [self.other_item])
        self.assertEqual(list(self.search(has_movements="yes", stock_state="available").context["page_obj"].object_list), [self.item])
        ItemImage.objects.create(item=self.item, uploaded_by=self.keeper, image="test.jpg")
        self.assertEqual(list(self.search(has_image="yes").context["page_obj"].object_list), [self.item])

    def test_date_range_validation_and_pagination(self):
        today = format_jalali(timezone.localdate())
        self.assertEqual(self.search(created_from=today, created_to=today).context["page_obj"].paginator.count, 2)
        invalid = self.search(stock_from="5", stock_to="1")
        self.assertTrue(invalid.context["form"].errors)
        self.assertEqual(invalid.context["page_obj"].paginator.count, 0)
        self.assertTrue(self.search(created_from="invalid").context["form"].errors)
        for index in range(26):
            make_bulk_item(code=f"PAGE-{index}", name=f"کالای صفحه {index}")
        response = self.search(q="کالای صفحه", page=2)
        self.assertEqual(response.context["page_obj"].number, 2)
        self.assertEqual(response.context["page_obj"].paginator.count, 26)
        self.assertIn("q=", response.context["querystring"])

    def test_only_relevant_filter_sections_expand(self):
        response = self.search(q="موتور", sort="name")
        self.assertFalse(any(expanded for _, _, expanded in response.context["groups"]))
        response = self.search(stock_from="۱٫۵")
        self.assertFalse(response.context["form"].errors)
        self.assertTrue(response.context["groups"][-1][2])
        self.assertEqual(response.context["page_obj"].paginator.count, 1)
        response = self.search(stock_from="bad")
        self.assertTrue(response.context["groups"][-1][2])

    def test_search_follows_category_branches(self):
        motors = Category.objects.create(name="موتورها", parent=self.category)
        electric = Category.objects.create(name="الکتریکی", parent=motors)
        sibling = Category.objects.create(name="اتصالات", parent=self.category)
        self.item.category = electric
        self.item.save(update_fields=["category"])
        self.other_item.category = sibling
        self.other_item.save(update_fields=["category"])
        uncategorized = make_bulk_item(code="NO-CAT", name="کالای دسته‌بندی نشده")
        for category, expected in (
            (self.category.pk, [self.item, self.other_item]),
            (motors.pk, [self.item]),
            (electric.pk, [self.item]),
            (sibling.pk, [self.other_item]),
            ("unknown", [uncategorized]),
        ):
            with self.subTest(category=category):
                response = self.search(category=category)
                self.assertCountEqual(response.context["page_obj"].object_list, expected)
                self.assertIn(f"category={category}", response.context["querystring"])
        self.assertEqual(self.search(category=motors.pk, is_active="no").context["page_obj"].paginator.count, 0)
        self.assertIn("category", self.search(category="invalid").context["form"].errors)

    def test_search_is_available_to_storekeeper_and_ceo(self):
        self.assertContains(self.search(), reverse("inventory:item_edit", args=[self.item.pk]))
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.client.force_login(User.objects.create_user(username="ceo", role=Role.CEO))
        response = self.search(category=self.category.pk)
        self.assertEqual(list(response.context["page_obj"].object_list), [self.item])
        self.assertContains(response, reverse("inventory:item_detail", args=[self.item.pk]))
        self.assertNotContains(response, reverse("inventory:item_edit", args=[self.item.pk]))
        self.assertContains(self.client.get(reverse("inventory:item_list")), self.url)
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)
