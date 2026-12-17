import json

from django.test import Client, TestCase
from django.urls import reverse

from inventory.models import AuditEvent, Notification
from inventory.tests.factories import make_manager, make_storekeeper


class DesktopNotificationTests(TestCase):
    def setUp(self):
        self.user = make_manager()
        self.other = make_storekeeper()
        event = AuditEvent.objects.create(kind="return_requested", record="REQ-1")
        self.notification = Notification.objects.create(recipient=self.user, event=event)
        self.other_notification = Notification.objects.create(recipient=self.other, event=event)

    def test_authentication_and_acknowledgement_are_scoped(self):
        url = reverse("inventory:desktop_notifications")
        self.assertEqual(self.client.get(url).status_code, 401)
        response = self.client.post(reverse("inventory:desktop_session"), data=json.dumps({"username": self.user.username, "password": "Test@12345"}), content_type="application/json")
        self.assertEqual(response.status_code, 200)
        result = self.client.get(url).json()
        self.assertEqual(result["count"], 1)
        self.assertEqual([row["id"] for row in result["notifications"]], [self.notification.pk])
        other_ack = reverse("inventory:desktop_acknowledge", args=[self.other_notification.pk])
        self.assertEqual(self.client.post(other_ack).status_code, 404)
        ack = reverse("inventory:desktop_acknowledge", args=[self.notification.pk])
        self.assertEqual(self.client.post(ack).status_code, 200)
        self.assertEqual(self.client.get(url).json()["notifications"], [])
        self.assertEqual(self.client.get(reverse("inventory:notifications")).status_code, 200)

    def test_invalid_credentials_are_rejected(self):
        response = self.client.post(reverse("inventory:desktop_session"), data=json.dumps({"username": self.user.username, "password": "wrong"}), content_type="application/json")
        self.assertEqual(response.status_code, 401)

    def test_count_includes_notifications_beyond_page_limit(self):
        Notification.objects.bulk_create([
            Notification(recipient=self.user, event=self.notification.event) for _ in range(105)
        ])
        self.client.force_login(self.user)
        result = self.client.get(reverse("inventory:desktop_notifications")).json()
        self.assertEqual(result["count"], 106)
        self.assertEqual(len(result["notifications"]), 100)
        after_id = result["notifications"][99]["id"]
        later = self.client.get(reverse("inventory:desktop_notifications"), {"after_id": after_id}).json()
        self.assertEqual(later["new_count"], 6)
        self.assertGreater(later["latest_id"], after_id)

    def test_session_and_acknowledgement_require_csrf(self):
        client = Client(enforce_csrf_checks=True)
        session_url = reverse("inventory:desktop_session")
        data = json.dumps({"username": self.user.username, "password": "Test@12345"})
        self.assertEqual(client.post(session_url, data=data, content_type="application/json").status_code, 403)
        token = client.get(session_url).json()["csrf_token"]
        response = client.post(session_url, data=data, content_type="application/json", HTTP_X_CSRFTOKEN=token)
        self.assertEqual(response.status_code, 200)
        ack = reverse("inventory:desktop_acknowledge", args=[self.notification.pk])
        self.assertEqual(client.post(ack).status_code, 403)
        self.assertEqual(client.post(ack, HTTP_X_CSRFTOKEN=response.json()["csrf_token"]).status_code, 200)
