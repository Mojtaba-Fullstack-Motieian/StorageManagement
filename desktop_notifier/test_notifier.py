import tempfile
import unittest
from queue import Empty, Queue
from pathlib import Path
from unittest.mock import MagicMock, patch

from desktop_notifier import notifier


class NotificationWindowTests(unittest.TestCase):
    def setUp(self):
        self.patches = [
            patch.object(notifier.App, "worker"),
            patch.object(notifier.App, "sound_worker"),
            patch.object(notifier.App, "set_startup"),
            patch.object(notifier.App, "create_tray", return_value=MagicMock()),
        ]
        for item in self.patches:
            item.start()
        self.app = notifier.App()
        self.app.root.update()

    def tearDown(self):
        if self.app.popup:
            self.app.popup.destroy()
            self.app.popup = None
        for callback in self.app.root.tk.call("after", "info"):
            self.app.root.after_cancel(callback)
        self.app.quit()
        for item in reversed(self.patches):
            item.stop()

    def send(self, event):
        self.app.events.put(event)
        with patch.object(self.app.root, "after"):
            self.app.drain()
        self.app.root.update()

    def test_single_window_count_ack_and_sound(self):
        rows = [{"id": 1, "message": "first", "record": "1"}]
        self.send(("rows", rows, 1))
        popup = self.app.popup
        self.assertTrue(popup.overrideredirect())
        self.assertEqual(self.app.sounds.qsize(), 1)
        rows.append({"id": 2, "message": "second", "record": "2"})
        self.send(("rows", rows, 2))
        self.assertIs(self.app.popup, popup)
        self.assertIn("2", self.app.popup_count.get())
        self.assertEqual(self.app.sounds.qsize(), 2)
        self.send(("ack", 1))
        self.assertIs(self.app.popup, popup)
        self.assertEqual(self.app.current_id, 2)
        self.send(("ack", 2))
        self.assertIsNone(self.app.popup)

    def test_pause_mute_and_resume(self):
        self.app.pause_minutes.set("1")
        self.app.pause_notifications()
        self.send(("rows", [{"id": 1, "message": "first", "record": "1"}], 1))
        self.assertIsNone(self.app.popup)
        self.assertEqual(self.app.sounds.qsize(), 0)
        self.app.muted.set(True)
        self.app.update_sound_block()
        self.app.resume_notifications()
        self.assertIsNotNone(self.app.popup)
        self.assertEqual(self.app.sounds.qsize(), 0)
        self.app.muted.set(False)
        self.app.update_sound_block()
        self.assertFalse(self.app.sound_blocked.is_set())

    def test_popup_blocks_quit_and_logout(self):
        self.send(("rows", [{"id": 1, "message": "first", "record": "1"}], 1))
        self.app.quit()
        self.app.signout()
        self.assertTrue(self.app.root.winfo_exists())
        self.assertEqual(self.app.commands.get_nowait(), ("restore",))
        self.assertTrue(self.app.commands.empty())


class AutomaticLoginTests(unittest.TestCase):
    def test_credentials_are_encrypted_and_used_after_session_expires(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            config = Path(directory) / "session.dat"
            with patch.object(notifier, "CONFIG", config), patch.object(notifier, "APP_DIR", Path(directory)):
                client = notifier.Client()
                client.url = "http://127.0.0.1:8011"
                client.credentials = {"username": "testuser", "password": "secret-password"}
                client.save()
                self.assertNotIn(b"secret-password", config.read_bytes())
                restored = notifier.Client()
                with patch.object(restored, "request", side_effect=[
                    {"csrf_token": "first", "authenticated": False},
                    {"csrf_token": "second"},
                    {"csrf_token": "third"},
                ]) as request:
                    restored.load()
                self.assertEqual(restored.credentials["username"], "testuser")
                self.assertEqual(request.call_count, 3)
                self.assertEqual(request.call_args.args[2]["password"], "secret-password")

    def test_unavailable_server_is_retried_at_startup(self):
        app = notifier.App.__new__(notifier.App)
        app.commands = MagicMock()
        app.commands.get.side_effect = [("restore",), Empty(), KeyboardInterrupt()]
        app.events = Queue()
        app.client = MagicMock()
        app.client.url = "http://127.0.0.1:8011"
        app.client.load.side_effect = [OSError("offline"), None]
        app.client.request.return_value = {"notifications": [], "count": 0, "latest_id": None, "new_count": 0}
        with patch.object(notifier, "CONFIG", MagicMock()), patch.object(notifier.time, "monotonic", side_effect=[0, 0, 11, 11, 11]):
            with self.assertRaises(KeyboardInterrupt):
                app.worker()
        self.assertEqual(app.client.load.call_count, 2)
        self.assertEqual(app.events.get_nowait()[0], "error")
        self.assertEqual(app.events.get_nowait()[0], "connected")


if __name__ == "__main__":
    unittest.main()
